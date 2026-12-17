"""Offline profile and state checks shared with historical checkout imports."""

import os
from pathlib import Path
from typing import Any

import yaml


def load_profile(path: Path, name: str, image: str) -> dict[str, Any]:
    """Require the archive's exact placement, image and loopback endpoint."""
    nodes = [{"role": "control-plane", "image": image, "labels": {"workload": "control-plane"}}]
    for workload, role in (("performance-generator", "generator"), ("sut", "sut")):
        nodes.append(
            {
                "role": "worker",
                "image": image,
                "labels": {"workload": workload, "perfeng.io/node-type": role},
            }
        )
    expected = {
        "kind": "Cluster",
        "apiVersion": "kind.x-k8s.io/v1alpha4",
        "name": name,
        "networking": {"apiServerAddress": "127.0.0.1"},
        "nodes": nodes,
    }
    if yaml.safe_load(path.read_text(encoding="utf-8")) != expected:
        raise ValueError("Local kind profile differs from the reviewed compatibility identity")
    return expected


def normalize_state_root(root: Path) -> Path:
    """Require an existing state directory with no symlink ancestors."""
    absolute = Path(os.path.abspath(root))
    try:
        resolved = absolute.resolve(strict=True)
    except OSError as error:
        raise ValueError("State root must be an existing ordinary directory") from error
    if not resolved.is_dir():
        raise ValueError("State root must be an existing ordinary directory")
    if any(candidate.is_symlink() for candidate in (absolute, *absolute.parents)):
        raise ValueError("Redirected local state is not allowed")
    return resolved


def kubeconfig(root: Path) -> Path:
    """Return the dedicated kubeconfig path after a symlink check."""
    path = root / ".local" / "perfeng-local.kubeconfig"
    if path.parent.resolve() != path.parent or path.resolve() != path or path.is_symlink():
        raise ValueError("Redirected local state is not allowed")
    return path


def check_nodes(data: dict[str, Any]) -> None:
    """Require the reviewed workload placement and healthy nodes."""
    nodes = data.get("items", [])
    if len(nodes) != 3:
        raise ValueError("Expected exactly three local kind nodes")
    labels = [node.get("metadata", {}).get("labels", {}).get("workload") for node in nodes]
    if sorted(str(label) for label in labels) != ["control-plane", "performance-generator", "sut"]:
        raise ValueError("Missing or duplicate node placement labels")
    for node in nodes:
        conditions = {
            item["type"]: item["status"] for item in node.get("status", {}).get("conditions", [])
        }
        if conditions.get("Ready") != "True" or node.get("spec", {}).get("unschedulable", False):
            raise ValueError("Node is not ready or is cordoned")
        for condition in ["MemoryPressure", "DiskPressure", "PIDPressure"]:
            if conditions.get(condition) != "False":
                raise ValueError("Node pressure is active or unknown")
        if conditions.get("NetworkUnavailable", "False") != "False":
            raise ValueError("Node network is unavailable")
