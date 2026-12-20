"""Build a digest-pinned local chart shared by network rendering and startup tests."""

import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
RELEASE = ROOT / "clusters/local-kind/isolated-network-local/releases.json"
DIGEST = "sha256:" + "a" * 64
IMAGE = "registry.invalid/cilium:1@" + DIGEST
INIT = [
    "config",
    "apply-sysctl-overwrites",
    "mount-bpf-fs",
    "clean-cilium-state",
    "install-cni-binaries",
]


def chart(extra=None):
    image = dict(repository="registry.invalid/cilium", tag="1", digest=DIGEST, genericDigest=DIGEST)
    defaults = dict(image=image, operator=dict(image=image), envoy=dict(image=image))
    values = yaml.safe_load(RELEASE.with_name("cilium-values.yaml").read_bytes())
    objects = [
        dict(
            kind="ConfigMap",
            metadata=dict(name="cilium-config"),
            data={
                "skip-crd-creation": "true",
                "kube-proxy-replacement": "true",
                "enable-gateway-api": "true",
                "enable-policy": "default",
                "host": "{{ .Values.k8sServiceHost }}",
            },
        ),
        dict(
            kind="GatewayClass",
            metadata=dict(name="cilium"),
            spec=dict(controllerName="io.cilium/gateway-controller"),
        ),
        dict(
            kind="ClusterRole",
            metadata=dict(name="cilium"),
            rules=[
                dict(
                    apiGroups=["apiextensions.k8s.io"],
                    resources=["customresourcedefinitions"],
                    verbs=verbs,
                )
                for verbs in [["get", "create"], ["delete"]]
            ]
            + [dict(resources=["pods"], verbs=["list"])],
        ),
    ]
    for name, budget in [
        ("cilium", values),
        ("cilium-operator", values["operator"]),
        ("cilium-envoy", values["envoy"]),
    ]:
        main = "cilium-agent" if name == "cilium" else name
        pod = dict(containers=[dict(name=main, image=IMAGE, resources=budget["resources"])])
        if name == "cilium":
            pod["initContainers"] = [dict(name=n, image=IMAGE) for n in INIT]
        objects.append(
            dict(
                kind="Deployment" if name == "cilium-operator" else "DaemonSet",
                metadata=dict(name=name, namespace="kube-system"),
                spec=dict(replicas=1, template=dict(spec=pod)),
            )
        )
    if extra:
        objects.append(extra)
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, value in {
            "Chart.yaml": "apiVersion: v2\nname: cilium\nversion: 1.0.0\n",
            "values.yaml": json.dumps(defaults),
            "templates/network.yaml": "\n---\n".join(
                json.dumps({"apiVersion": "v1", **item}) for item in objects
            ),
        }.items():
            data = value.encode()
            header = tarfile.TarInfo("cilium/" + name)
            header.size = len(data)
            archive.addfile(header, io.BytesIO(data))
    return gzip.compress(stream.getvalue(), mtime=0)


def staged(data):
    release = json.loads(RELEASE.read_bytes())
    release["cilium"]["sha256"] = hashlib.sha256(data).hexdigest()
    return release
