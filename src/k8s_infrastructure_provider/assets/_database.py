"""Render only reviewed database Deployments with local kubectl Kustomize."""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import subprocess  # noqa: S404  Only the local, pinned kubectl renderer.
from collections.abc import Mapping
from copy import deepcopy
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from ._manifests import DatabaseRelease, Manifest

_GROUPS = ("cert-manager", "cnpg", "barman")
_CONSUMER = "k8s-infrastructure.io/consumer"
# Canonical inputs and static Deployment outputs from the reviewed release.
# See docs/database-and-storage.md for the projections and upgrade procedure.
_SOURCE = "24105feadb719cf7132fa7edf4f200eaf217e4d911be8ec29de35feadee9c4bc"
_RENDERED = {
    "base": "e59fe72f74c3beaad5e6445e1d6bb1135d28e48451f03318126bd8200935a22f",
    "minimal": "bbab3d0a3c7cc84d441a98fb5ebd185904c265efe66894d6d673459d003e5d06",
    "checkout": "f34e4517f54a81d776c3d242cfd714f397e17dad418aa8400a9f3cb97062d8ff",
}


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _reviewed_inputs(groups: Mapping[str, list[Manifest]], sidecar: str) -> list[Manifest]:
    # Bind group and order, all pod authority, selectors, arguments and the
    # entire public sidecar Secret before any patch can conceal drift.
    inventory: list[tuple[str, object]] = []
    deployments = []
    public = []
    for group in _GROUPS:
        for item in groups[group]:
            if item["kind"] == "CustomResourceDefinition":
                meta = item["metadata"]
                inventory.append((group, [item["apiVersion"], meta["name"], meta.get("namespace")]))
            elif item["kind"] in {"Deployment", "Secret"}:
                inventory.append((group, item))
                if item["kind"] == "Deployment":
                    deployments.append(item)
                else:
                    public.append(item)
    if _digest(inventory) != _SOURCE:
        raise ValueError("Database controller authority, public Secret or API inventory differs")
    (config,) = public
    tag = base64.b64decode(config["data"]["SIDECAR_IMAGE"]).decode()
    if tag != sidecar.partition("@")[0]:
        raise ValueError("Barman sidecar source differs")
    return deployments


def _stage_overlay(root: Path, source: str, resource: str) -> None:
    data = files(__package__).joinpath("database", source).read_bytes()
    overlay: Manifest = yaml.safe_load(data)
    # --network=false governs functions only. Exclude remote resources,
    # generators and external patch files before kubectl reads the overlay.
    allowed = {"apiVersion", "kind", "resources", "images", "patches"}
    if set(overlay) - allowed or overlay.get("resources") != [resource]:
        raise ValueError("Database overlay requires one local input")
    if any(set(patch) != {"target", "patch"} for patch in overlay["patches"]):
        raise ValueError("Database overlay requires targeted inline patches")
    (root / "kustomization.yaml").write_text(json.dumps(overlay), encoding="utf-8")


def _kubectl(root: Path, *args: str) -> bytes:
    binary = shutil.which("kubectl")
    if not binary:
        raise ValueError("Stage kubectl v1.35.0 on PATH for database rendering")
    try:
        return subprocess.run(  # noqa: S603  Fixed local arguments, no shell or inherited credentials.
            [str(Path(binary).resolve()), *args],
            cwd=root,
            env={"HOME": str(root), "KUBECONFIG": "/dev/null", "PATH": ""},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=True,
        ).stdout
    except subprocess.SubprocessError as error:
        raise ValueError("Local database Kustomize command failed or timed out") from error


def _controllers(
    inputs: list[Manifest], profile: str, images: Mapping[str, str]
) -> dict[str, Manifest]:
    with TemporaryDirectory(prefix="database-render-") as directory:
        root = Path(directory)
        version = json.loads(_kubectl(root, "version", "--client", "-o", "json"))
        if (
            version["clientVersion"]["gitVersion"] != "v1.35.0"
            or version["kustomizeVersion"] != "v5.7.1"
        ):
            raise ValueError("Database rendering requires kubectl v1.35.0 with Kustomize v5.7.1")
        base = root / "base"
        base.mkdir()
        _stage_overlay(base, "base/kustomization.yaml", "controllers.yaml")
        (base / "controllers.yaml").write_text(yaml.safe_dump_all(inputs), encoding="utf-8")
        if profile != "base":
            _stage_overlay(root, profile + ".yaml", "base")
        output = _kubectl(
            root,
            "kustomize",
            "base" if profile == "base" else ".",
            "--network=false",
            "--enable-alpha-plugins=false",
            "--enable-helm=false",
            "--load-restrictor=LoadRestrictionsRootOnly",
        )
    docs = list(yaml.safe_load_all(output))
    result = {doc["metadata"]["name"]: doc for doc in docs}
    if len(result) != len(docs) or _digest(result) != _RENDERED[profile]:
        raise ValueError("Database rendered controllers differ from the reviewed profile")
    for name, doc in result.items():
        key = {"cnpg-controller-manager": "cnpg", "barman-cloud": "barman"}.get(name, name)
        container = doc["spec"]["template"]["spec"]["containers"][0]
        if container["image"] != images[key]:
            raise ValueError("Database controller image selection differs")
        if (
            name == "cert-manager"
            and "--acme-http01-solver-image=" + images["acme-solver"] not in container["args"]
        ):
            raise ValueError("Database solver image selection differs")
    return result


def _owned(
    original: Manifest, controllers: Mapping[str, Manifest], labels: Mapping[str, str], sidecar: str
) -> Manifest:
    kind, meta = original["kind"], original["metadata"]
    name = meta["name"]
    item = deepcopy(original)
    if kind == "Deployment":
        item = controllers[name]
        item["spec"]["template"]["spec"]["nodeSelector"][_CONSUMER] = labels[_CONSUMER]
    elif kind == "Secret":
        item = {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "data": {"SIDECAR_IMAGE": sidecar},
        }
    elif kind == "Service":
        item["spec"].setdefault("type", "ClusterIP")
    retained = {
        k: v
        for k, v in meta.get("labels", {}).items()
        if not k.startswith("rbac.authorization.k8s.io/aggregate-to-")
    }
    item["metadata"] = {**meta, "labels": {**retained, **labels}}
    return item


def _profile(*, minimal: bool, worker_labels: Mapping[str, str] | None) -> str:
    if worker_labels is None:
        return "minimal" if minimal else "base"
    if minimal or worker_labels != {"perfeng.io/node-type": "sut"}:
        raise ValueError("Unexpected database worker selection")
    return "checkout"


def database_labels(consumer: str, release: Mapping[str, object]) -> dict[str, str]:
    """Bind ownership to the complete selection used by existing installations."""
    return {
        "app.kubernetes.io/managed-by": "k8s-infrastructure",
        _CONSUMER: consumer,
        "k8s-infrastructure.io/capability": "database",
        "k8s-infrastructure.io/database-selection": _digest(release)[:32],
    }


def render_database(
    groups: Mapping[str, list[Manifest]],
    *,
    release: DatabaseRelease,
    consumer: str,
    minimal: bool,
    worker_labels: Mapping[str, str] | None = None,
) -> dict[str, list[Manifest]]:
    """Render verified assets in install order, binding only reviewed target fields."""
    images = release["images"]
    labels = database_labels(consumer, release)
    profile = _profile(minimal=minimal, worker_labels=worker_labels)
    controllers = _controllers(_reviewed_inputs(groups, images["sidecar"]), profile, images)
    result: dict[str, list[Manifest]] = {}
    seen = set()
    for group in _GROUPS:
        documents = groups[group]
        bound = {
            item["roleRef"]["name"]
            for item in documents
            if item["kind"] in {"ClusterRoleBinding", "RoleBinding"}
        }
        result[group] = []
        for original in documents:
            kind, meta = original["kind"], original["metadata"]
            name = meta["name"]
            if kind == "ClusterRole" and name not in bound:
                continue
            item = _owned(original, controllers, labels, images["sidecar"])
            identity = (item["kind"], name, meta.get("namespace"))
            if identity in seen:
                raise ValueError("Database resources must have disjoint ownership")
            seen.add(identity)
            result[group].append(item)
    return result
