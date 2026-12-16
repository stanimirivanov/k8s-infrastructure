"""Validate and stage the reviewed namespaced Argo Workflows manifest."""

from __future__ import annotations

import hashlib
import re
from collections import Counter

import yaml

from .asset_transport import fetch_assets

CRDS = frozenset(
    f"{name}.argoproj.io"
    for name in (
        "clusterworkflowtemplates",
        "cronworkflows",
        "workflowartifactgctasks",
        "workfloweventbindings",
        "workflows",
        "workflowtaskresults",
        "workflowtasksets",
        "workflowtemplates",
    )
)
KINDS = Counter(
    {
        "CustomResourceDefinition": 8,
        "ConfigMap": 1,
        "Deployment": 2,
        "PriorityClass": 1,
        "Role": 2,
        "RoleBinding": 2,
        "Service": 1,
        "ServiceAccount": 2,
    }
)
MAX_MANIFEST_BYTES = 16 * 1024 * 1024


def validate_selection(selection: object) -> dict[str, str]:
    """Require the exact versioned namespaced manifest URL and SHA-256 pin."""
    if not isinstance(selection, dict) or set(selection) != {"version", "url", "sha256"}:
        raise ValueError("Invalid Argo Workflows release selection")
    version, url, digest = (selection[key] for key in ("version", "url", "sha256"))
    if (
        not isinstance(version, str)
        or re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version) is None
        or url
        != f"https://github.com/argoproj/argo-workflows/releases/download/{version}/namespace-install.yaml"
        or not isinstance(digest, str)
        or re.fullmatch(r"[0-9a-f]{64}", digest) is None
    ):
        raise ValueError("Argo Workflows requires an official versioned manifest and SHA-256")
    return {"version": version, "url": url, "sha256": digest}


def validate_manifest(data: bytes, selection: dict[str, str]) -> None:
    """Check the pinned asset's topology after its byte identity is proven."""
    if hashlib.sha256(data).hexdigest() != selection["sha256"]:
        raise ValueError("Argo Workflows manifest SHA-256 mismatch")
    _validate_topology(data, selection)


def _validate_topology(data: bytes, selection: dict[str, str]) -> None:
    documents = list(yaml.safe_load_all(data))
    if Counter(document.get("kind") for document in documents) != KINDS:
        raise ValueError("Argo Workflows manifest resource inventory changed")
    resources = {(item["kind"], item["metadata"]["name"]): item for item in documents}
    if {name for kind, name in resources if kind == "CustomResourceDefinition"} != CRDS:
        raise ValueError("Argo Workflows CRD inventory changed")
    if {name for kind, name in resources if kind == "Role"} != {
        "argo-role",
        "argo-server-role",
    }:
        raise ValueError("Argo Workflows namespaced roles changed")
    if {name for kind, name in resources if kind == "RoleBinding"} != {
        "argo-binding",
        "argo-server-binding",
    }:
        raise ValueError("Argo Workflows namespaced bindings changed")
    for binding, role, account in (
        ("argo-binding", "argo-role", "argo"),
        ("argo-server-binding", "argo-server-role", "argo-server"),
    ):
        item = resources["RoleBinding", binding]
        if item["roleRef"] != {
            "apiGroup": "rbac.authorization.k8s.io",
            "kind": "Role",
            "name": role,
        } or item["subjects"] != [{"kind": "ServiceAccount", "name": account}]:
            raise ValueError("Argo Workflows binding is not namespace-scoped")
    service = resources["Service", "argo-server"]
    if service["spec"].get("type", "ClusterIP") != "ClusterIP" or "externalIPs" in service["spec"]:
        raise ValueError("Argo Workflows server must remain internal")
    for name, account, image, args in (
        ("argo-server", "argo-server", "quay.io/argoproj/argocli", ["server", "--namespaced"]),
        (
            "workflow-controller",
            "argo",
            "quay.io/argoproj/workflow-controller",
            ["--namespaced"],
        ),
    ):
        deployment = resources["Deployment", name]
        pod = deployment["spec"]["template"]["spec"]
        container = pod["containers"][0]
        if (
            container.get("args") != args
            or container["image"] != f"{image}:{selection['version']}"
            or pod["serviceAccountName"] != account
        ):
            raise ValueError(f"Argo Workflows {name} is not pinned and namespaced")


def download_manifest(selection: dict[str, str]) -> bytes:
    """Fetch bounded official bytes; a changed release asset cannot be applied."""
    selection = validate_selection(selection)
    (data,) = fetch_assets(
        [(selection["url"], selection["sha256"])],
        limit=MAX_MANIFEST_BYTES,
        operation_timeout=120,
        transfer_timeout=120,
    )
    _validate_topology(data, selection)
    return data
