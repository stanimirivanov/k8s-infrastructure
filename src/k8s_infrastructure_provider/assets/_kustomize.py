"""Stage reviewed package data for bounded offline kubectl Kustomize."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess  # noqa: S404  Only the local, pinned kubectl renderer.
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from ._manifests import Manifest, _load_documents


def digest(value: object) -> str:
    """Hash normalized objects in release order."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _stage_overlay(root: Path, source: str, resource: str, namespace: str | None = None) -> None:
    data = files(__package__).joinpath(source).read_bytes()
    overlay: Manifest = yaml.safe_load(data)
    # --network=false governs functions only. Exclude remote resources,
    # generators and external patch files before kubectl reads the overlay.
    allowed = {"apiVersion", "kind", "resources", "images", "patches"}
    if namespace is not None:
        allowed.add("replacements")
        if any(set(rule) != {"source", "targets"} for rule in overlay.get("replacements", [])):
            raise ValueError("Only inline Kustomize replacements are supported")
    if set(overlay) - allowed or overlay.get("resources") != [resource]:
        raise ValueError("Controller overlay requires one local input")
    if any(set(patch) != {"target", "patch"} for patch in overlay["patches"]):
        raise ValueError("Controller overlay requires targeted inline patches")
    if namespace is not None:
        overlay["namespace"] = namespace
    (root / "kustomization.yaml").write_text(json.dumps(overlay), encoding="utf-8")


def _kubectl(root: Path, *args: str) -> bytes:
    binary = shutil.which("kubectl")
    if not binary:
        raise ValueError("Stage kubectl v1.35.0 on PATH for controller rendering")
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
        raise ValueError("Local controller Kustomize command failed or timed out") from error


def render_local(
    inputs: list[Manifest], *, directory: str, profile: str, namespace: str | None = None
) -> list[Manifest]:
    """Build a fixed local base and optional profile with no ambient cluster access."""
    with TemporaryDirectory(prefix="controller-render-") as temporary:
        root = Path(temporary)
        version = json.loads(_kubectl(root, "version", "--client", "-o", "json"))
        if (
            version["clientVersion"]["gitVersion"] != "v1.35.0"
            or version["kustomizeVersion"] != "v5.7.1"
        ):
            raise ValueError("Controller rendering requires kubectl v1.35.0 with Kustomize v5.7.1")
        base = root / "base"
        base.mkdir()
        _stage_overlay(base, directory + "/base/kustomization.yaml", "controllers.yaml", namespace)
        (base / "controllers.yaml").write_text(
            "\n---\n".join(map(json.dumps, inputs)), encoding="utf-8"
        )
        if profile != "base":
            _stage_overlay(root, directory + "/" + profile + ".yaml", "base")
        output = _kubectl(
            root,
            "kustomize",
            "base" if profile == "base" else ".",
            "--network=false",
            "--enable-alpha-plugins=false",
            "--enable-helm=false",
            "--load-restrictor=LoadRestrictionsRootOnly",
        )
    return _load_documents(output)
