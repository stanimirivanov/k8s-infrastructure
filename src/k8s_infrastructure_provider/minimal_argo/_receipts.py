"""Verify private journal identity, dormant workloads and governing documents."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

from .. import reference  # noqa: TID252  Use the selected archive.
from ..delegated_argo import compat  # noqa: TID252  Use the selected archive.
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ..network import resources  # noqa: TID252  Use the selected archive.
from ._fence import FENCE_CONFIG
from ._pods import spec_digest

type Document = dict[str, Any]


digest = admission.digest
normalized = resources.normalized
pod_bounds = resources.pod_bounds
read_bounded = isolated.read_bounded

SCHEMA = "minimal-argo-lifecycle.v1"
ACTIONS = ("install", "suspend", "resume", "status", "qualify", "cycle")
GOVERNING_KINDS = {
    "Namespace",
    "ConfigMap",
    "Role",
    "RoleBinding",
    "ValidatingAdmissionPolicy",
    "ValidatingAdmissionPolicyBinding",
}
INSTALLATION = "k8s-infrastructure.io/argo-lifecycle-installation"


def receipt_path(target: Target) -> Path:
    return target.directory / f"{target.name}.argo-lifecycle.json"


def private(path: Path) -> None:
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_mode & 0o077
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
    ):
        raise ValueError("Expected private local Argo evidence")


def load_receipt(path: Path, expected: Document) -> Document:
    private(path)
    result = json.loads(read_bounded(path, 1024**2))
    if not isinstance(result, dict) or any(result.get(k) != v for k, v in expected.items()):
        raise ValueError("Argo lifecycle receipt identity differs from target, source or assets")
    return result


def summary(target: Target, receipt: Document, controllers: Document) -> Document:
    return {
        "target": target.name,
        "incarnation": receipt["incarnation"],
        "phase": receipt["phase"],
        "controllers": controllers,
        "evidence": receipt_path(target).name,
        "installedAcceptance": False,
    }


def check_installed_document(expected: Document, actual: Document) -> None:
    compat.verify_ownership(expected, actual)
    compat.verify_security(expected, actual)
    if expected["kind"] == "ConfigMap" and (
        any(expected.get(key, {}) != actual.get(key, {}) for key in ("data", "binaryData"))
        or expected.get("immutable", False) != actual.get("immutable", False)
    ):
        raise ValueError("Existing Argo configuration differs from the reviewed installation")


def governing_digest(item: Document) -> str:
    body = {key: value for key, value in item.items() if key not in {"metadata", "status"}}
    if reference(item)[:2] == ("ConfigMap", FENCE_CONFIG):
        body.pop("data", None)
    return digest({"body": body, "labels": item["metadata"].get("labels", {})})


def check_dormant_workload(
    expected: Document, actual: Document, recorded: Document | None
) -> Document:
    check_installed_document(expected, actual)
    metadata = actual["metadata"]
    if (
        reference(expected) != reference(actual)
        or metadata.get("annotations", {}).get(INSTALLATION)
        != expected["metadata"]["annotations"][INSTALLATION]
        or not metadata.get("uid")
        or actual["spec"]["replicas"] != 0
    ):
        raise ValueError("Dormant Argo workload does not belong to the recorded installation")
    bounds = pod_bounds(actual["spec"]["template"]["spec"])
    if normalized(bounds) != normalized(pod_bounds(expected["spec"]["template"]["spec"])):
        raise ValueError("Dormant Argo workload has unreviewed startup resources")
    result = {
        "kind": actual["kind"],
        "namespace": metadata["namespace"],
        "uid": metadata["uid"],
        "specDigest": spec_digest(actual),
    }
    if recorded is not None and result != recorded:
        raise ValueError("Recorded dormant Argo workload changed")
    return result


def check_replica_checkpoint(
    live: Document, completed: Document, pending: str | None, intent: Document
) -> None:
    for name, workload in live.items():
        replicas = workload["spec"]["replicas"]
        allowed = {0, intent[name]} if name == pending else {completed.get(name, 0)}
        if replicas not in allowed:
            raise ValueError("Argo replica intent changed outside the recorded restoration")
