"""Supply credential-free upstream streams in asset worker subprocesses."""

import hashlib
import json
import os
import time
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


class FixtureResponse(BytesIO):
    status = 200

    def getheader(self, name, default=None):
        return default


class SlowResponse(FixtureResponse):
    def read(self, size=-1):
        time.sleep(0.05)
        return super().read(min(1, size))


def _open(self, fullurl, data=None, timeout=None):
    root = Path(os.environ["ASSET_HTTP_FIXTURE"])
    if timeout != 30:
        raise AssertionError("Unexpected socket timeout")
    mode = os.environ.get("ASSET_HTTP_MODE")
    if mode:
        (root / f"started-{os.getpid()}").touch()
    if mode == "timeout":
        raise TimeoutError("private upstream detail")
    if mode == "blocked":
        time.sleep(60)
    data = (root / hashlib.sha256(fullurl.encode()).hexdigest()).read_bytes()
    return SlowResponse(data) if mode == "slow" else FixtureResponse(data)


def install():
    from urllib.request import OpenerDirector

    OpenerDirector.open = _open


def environment(directory, mode=""):
    (directory / "sitecustomize.py").write_text(
        "try:\n"
        "    from tests.fixtures.asset_http import install\n"
        "    install()\n"
        "except Exception as error:\n"
        "    raise SystemExit('offline HTTP fixture unavailable') from error\n",
        encoding="utf-8",
    )
    return patch.dict(
        os.environ,
        {
            "PATH": str(directory / "no-provider-tools"),
            "PYTHONPATH": os.pathsep.join((str(directory), str(ROOT))),
            "PYTHONDONTWRITEBYTECODE": "1",
            "ASSET_HTTP_FIXTURE": str(directory),
            "ASSET_HTTP_MODE": mode,
        },
    )


def stage(directory, asset, content):
    asset["sha256"] = hashlib.sha256(content).hexdigest()
    path = directory / hashlib.sha256(asset["url"].encode()).hexdigest()
    path.write_bytes(content)
    return path


def stage_network(directory, selection, gateway_names):
    chart = b"fixture chart bytes\x00\xff"
    chart_file = stage(directory, selection["cilium"], chart)
    gateway = [
        {"kind": "CustomResourceDefinition", "metadata": {"name": name}}
        for name in sorted(gateway_names)
    ]
    stage(directory, selection["gateway"], "\n---\n".join(map(json.dumps, gateway)).encode())
    cilium = []
    for index, asset in enumerate(selection["ciliumCRDs"]):
        resource = {
            "kind": "CustomResourceDefinition",
            "metadata": {"name": f"fixture-{index}.cilium.io"},
        }
        cilium.append(resource)
        stage(directory, asset, json.dumps(resource).encode())
    return chart_file, chart, gateway + cilium


def stage_database(directory, selection):
    import yaml

    expected = {
        name: [{"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": name}}]
        for name in selection["assets"]
    }
    # A synthetic manifest must not impersonate a release with a required signature.
    pin = selection["assets"]["cnpg"]
    pin["url"] = pin["url"].replace(pin["version"], "0.0.0")
    pin["version"] = "0.0.0"
    asset_files = {}
    for name, documents in expected.items():
        if name == "kind-storage":
            reference = ROOT / "src/k8s_infrastructure_provider/assets/kind-storage.yaml"
            expected[name] = list(yaml.safe_load_all(reference.read_bytes()))
        else:
            asset_files[name] = stage(
                directory, selection["assets"][name], json.dumps(documents[0]).encode()
            )

    return asset_files, expected


def workflow_resources(version: str, crds) -> list[dict[str, object]]:
    resources: list[dict[str, object]] = [
        {"kind": "CustomResourceDefinition", "metadata": {"name": name}} for name in sorted(crds)
    ]
    resources.extend(
        {"kind": kind, "metadata": {"name": name}}
        for kind, name in (
            ("ConfigMap", "workflow-controller-configmap"),
            ("PriorityClass", "workflow-controller"),
            ("Role", "argo-role"),
            ("Role", "argo-server-role"),
            ("ServiceAccount", "argo"),
            ("ServiceAccount", "argo-server"),
        )
    )
    resources.append({"kind": "Service", "metadata": {"name": "argo-server"}, "spec": {}})
    for name, role, account in (
        ("argo-binding", "argo-role", "argo"),
        ("argo-server-binding", "argo-server-role", "argo-server"),
    ):
        resources.append(
            {
                "kind": "RoleBinding",
                "metadata": {"name": name},
                "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": role},
                "subjects": [{"kind": "ServiceAccount", "name": account}],
            }
        )
    for name, image, account, args in (
        ("workflow-controller", "workflow-controller", "argo", ["--namespaced"]),
        ("argo-server", "argocli", "argo-server", ["server", "--namespaced"]),
    ):
        pod = {
            "serviceAccountName": account,
            "containers": [{"image": f"quay.io/argoproj/{image}:{version}", "args": args}],
        }
        resources.append(
            {
                "kind": "Deployment",
                "metadata": {"name": name},
                "spec": {"template": {"spec": pod}},
            }
        )
    return resources
