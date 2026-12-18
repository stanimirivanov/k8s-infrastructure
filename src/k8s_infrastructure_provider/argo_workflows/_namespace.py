"""Validate declared and observed Workflows namespace ownership."""

import json
from pathlib import Path
from typing import Any

import yaml

ADDON = Path("clusters/local-kind/perfeng-local/addons/argo-workflows")
NAMESPACE = "argo-workflows"


def declared(root: Path, version: str) -> dict[str, Any]:
    """Require the exact owner and selected release label."""
    value = yaml.safe_load((root / ADDON / "namespace.yaml").read_text(encoding="utf-8"))
    expected = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {
            "name": NAMESPACE,
            "labels": {
                "app.kubernetes.io/name": NAMESPACE,
                "app.kubernetes.io/version": version,
                "app.kubernetes.io/managed-by": "k8s-infrastructure",
                "app.kubernetes.io/part-of": "kubernetes-substrate",
            },
        },
    }
    if value != expected:
        raise ValueError("Invalid Argo Workflows namespace identity")
    return expected


def namespace_command(kube: list[str]) -> list[str]:
    """Build a namespace lookup that permits a missing object."""
    return [*kube, "get", "namespace", NAMESPACE, "--ignore-not-found", "-o", "json"]


def validate_live_namespace(output: str, expected: dict[str, Any], *, allow_missing: bool) -> None:
    """Require the reviewed identity, allowing absence only as requested."""
    if not output.strip():
        if allow_missing:
            return
        raise ValueError("Argo Workflows namespace is missing")
    value = json.loads(output)
    if not isinstance(value, dict):
        raise ValueError("Invalid Argo Workflows namespace response")
    metadata = value.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("Invalid Argo Workflows namespace response")
    labels = metadata.get("labels", {})
    if not isinstance(labels, dict):
        raise ValueError("Invalid Argo Workflows namespace response")
    if (
        value.get("apiVersion") != "v1"
        or value.get("kind") != "Namespace"
        or metadata.get("name") != NAMESPACE
        or any(labels.get(key) != item for key, item in expected["metadata"]["labels"].items())
    ):
        raise ValueError("Argo Workflows namespace has an unexpected owner or version")
