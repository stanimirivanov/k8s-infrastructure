"""Bind historical preparation and live node identities for staging and Argo."""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..capacity import Repair  # noqa: TID252  Use the selected archive.
from ..cold_start import Bootstrap, Preparation, compat  # noqa: TID252  Use the selected archive.
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ._catalog import ROLES

type Document = dict[str, Any]
bootstrap = compat.checks
preparation = compat.preparation
normalize_state_root = preparation.normalize_state_root
MINIMAL_PROFILE = preparation.MINIMAL_PROFILE
host = admission.observation
GIB = admission.GIB
digest = admission.digest
__all__ = [
    "Attempt",
    "UID",
    "private_directory",
    "receipt_object",
    "prepared_attempt",
    "stage_binding",
    "verify_live",
]

UID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


@dataclass(frozen=True)
class Attempt:
    """Hold verified preparation, ownership and cold-bootstrap evidence."""

    target: Target
    directory_info: os.stat_result
    selection: Document
    request: Document
    admission: Document
    owner: Document
    cold: Document
    journals: list[Document]


def private_directory(path: Path) -> os.stat_result:
    canonical = normalize_state_root(path)
    descriptor = os.open(canonical, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(descriptor)
        preparation.verify_directory(path, info)
        return info
    finally:
        os.close(descriptor)


def prepared_attempt(provider: Bootstrap, path: Path) -> Attempt:
    """Bind the host preparation and historical cold bootstrap at this path."""
    directory_info = private_directory(path)
    selection = preparation.private_selection(path / "selection.json")
    target = Target(
        selection["consumer"],
        selection["dockerContext"],
        path,
        MINIMAL_PROFILE,
        selection["loopbackHttpsPort"],
    )
    if (
        not target.consumer.startswith("qual-")
        or not re.fullmatch(rf"{target.name}-[0-9a-f]{{16}}", path.name)
        or str(path.parent) != selection["attemptsRoot"]
        or path.is_relative_to(provider.root)
    ):
        raise failure.IdentityMismatch("Expected a disposable private preparation attempt")
    private_directory(target.directory)
    request = preparation.request_for(selection, target)
    if preparation.private_json(path / "admission-request.json") != request:
        raise failure.IdentityMismatch("Prepared admission request changed")
    prepared = receipt_object(preparation.private_json(path / "admission.json"))
    preparation_admission = receipt_object(prepared.get("admission"))
    target_identity = provider.lifecycle.profiles.identity(target)
    expected = {
        "action": "prepare",
        "target": target.name,
        "context": target.context,
        "profileDigest": target_identity["profileDigest"],
        "stateRoot": str(path),
        "kubeconfig": str(target.path("kubeconfig")),
        "selectionDigest": digest(selection),
        "requestDigest": digest(request),
        "providerRevision": selection["providerRevision"],
        "artifactDigest": selection["artifactDigest"],
        "dockerEndpoint": selection["dockerEndpoint"],
        "dockerEngineId": selection["dockerEngineId"],
        "hostId": selection["hostId"],
        "toolingCgroupIds": selection["toolingCgroupIds"],
        "diskPhysicalIds": selection["diskPhysicalIds"],
    }
    if (
        any(prepared.get(key) != value for key, value in expected.items())
        or prepared.get("artifactVerified") is not True
        or prepared.get("liveAdmission") is not True
        or preparation_admission.get("admitted") is not True
        or preparation_admission.get("requestDigest") != expected["requestDigest"]
        or preparation_admission.get("hostId") != selection["hostId"]
    ):
        raise failure.IdentityMismatch("Expected admitted evidence for the prepared target")

    owner = provider.lifecycle.state.load(target)
    cold = receipt_object(
        preparation.private_json(bootstrap.artifact_path(target, "bootstrap.json"))
    )
    previous = receipt_object(cold.get("admission"))
    cold_available(previous)
    cold_accounts = receipt_object(cold.get("memoryAccountIdentities"))
    if (
        owner["phase"] != "provisioned"
        or owner["endpoint"] != selection["dockerEndpoint"]
        or cold.get("nonce") != owner["nonce"]
        or any(cold.get(key) != value for key, value in target_identity.items())
        or cold.get("phase") != "pre-cilium-allocatable"
        or cold.get("stage") != "pre-cilium"
        or cold.get("coldBootstrapQualified") is not True
        or cold.get("artifactDigest") != selection["artifactDigest"]
        or cold.get("sourceProvenance")
        != {
            "providerRevision": selection["providerRevision"],
            "providerDirty": False,
            "sourceBinding": "git-observed",
        }
        or previous.get("requestDigest") != expected["requestDigest"]
        or previous.get("hostId") != selection["hostId"]
        or previous.get("admitted") is not True
        or any(
            cold_accounts.get(key) != value for key, value in selection["toolingCgroupIds"].items()
        )
    ):
        raise failure.IdentityMismatch("Cold bootstrap differs from approved preparation")
    journals = _verified_nodes(provider, target, owner, cold)
    preparation.verify_directory(path, directory_info)
    return Attempt(target, directory_info, selection, request, prepared, owner, cold, journals)


def _verified_nodes(
    provider: Bootstrap, target: Target, owner: Document, cold: Document
) -> list[Document]:
    allocatable = receipt_object(cold.get("allocatable"))
    for node in receipt_object(allocatable.get("nodes")).values():
        receipt_object(node)
    provider.check_allocatable(allocatable, target, owner["incarnation"])
    journals = read_journals(target)
    bootstrap.verify_journals(target, owner, journals)
    if (
        journals != cold.get("nodes")
        or any(
            row.get("role") != role
            or row["name"] != f"{target.name}-{role}"
            or not isinstance(row.get("id"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", row["id"])
            for role, row in zip(ROLES, journals, strict=True)
        )
        or {row["name"]: row["id"] for row in journals} != owner["nodeIds"]
        or not isinstance(owner["incarnation"], str)
        or not UID.fullmatch(owner["incarnation"])
    ):
        raise failure.IdentityMismatch("Cold-bootstrap journal or node identity differs")
    kernel = receipt_object(cold.get("kernelEvidence"))
    if set(kernel) != set(owner["nodeIds"]) or any(
        not isinstance(receipt_object(row).get(field), str)
        for row in kernel.values()
        for field in ("id", "startedAt", "cgroupIdentity")
    ):
        raise failure.IdentityMismatch("Invalid cold-kernel evidence")
    return journals


def receipt_object(value: object) -> Document:
    if not isinstance(value, dict):
        raise ValueError("Malformed private staging evidence")
    return value


def read_journals(target: Target) -> list[Document]:
    directory = bootstrap.artifact_path(target, "bounded-docker")
    private_directory(directory)
    journals = [
        receipt_object(preparation.private_json(directory / f"{target.name}-{role}.json"))
        for role in ROLES
    ]
    if any(
        not isinstance(row.get(field), str)
        for row in journals
        for field in ("name", "nonce", "target", "phase")
    ):
        raise ValueError("Invalid private node journal")
    return journals


def stage_binding(
    provider: Bootstrap,
    selected: Attempt,
    phase: str,
    images: dict[str, list[str]],
    staging_artifact: str,
) -> Document:
    """Return the immutable review fields shared by staging and its consumers."""
    return {
        "version": 1,
        "action": "stage-images",
        "phase": phase,
        "stateRoot": str(selected.target.state_root),
        "attemptDirectoryId": digest(
            [
                selected.selection["hostId"],
                selected.directory_info.st_dev,
                selected.directory_info.st_ino,
            ]
        ),
        **provider.lifecycle.profiles.identity(selected.target),
        "providerRevision": selected.selection["providerRevision"],
        "artifactDigest": selected.selection["artifactDigest"],
        "stagingArtifactDigest": staging_artifact,
        "selectionDigest": selected.admission["selectionDigest"],
        "preparationReceiptDigest": digest(selected.admission),
        "bootstrapReceiptDigest": digest(selected.cold),
        "dockerEngineId": selected.selection["dockerEngineId"],
        "dockerEndpoint": selected.selection["dockerEndpoint"],
        "nonce": selected.owner["nonce"],
        "incarnation": selected.owner["incarnation"],
        "nodeIds": selected.owner["nodeIds"],
        "images": images,
    }


def verify_live(
    provider: Bootstrap, attempt: Attempt, expected_uids: Document | None = None
) -> dict[str, str]:
    """Recheck the prepared host and both original nodes without requiring CNI."""
    target, selection = attempt.target, attempt.selection
    if host.host_id() != selection["hostId"]:
        raise failure.IdentityMismatch("Reviewed host boot changed")
    Preparation(provider).verify_daemon(target, selection)
    if provider.lifecycle.owned(target, require_ready=False) != attempt.owner:
        raise failure.IdentityMismatch("Prepared owner record changed")
    if read_journals(target) != attempt.journals:
        raise failure.IdentityMismatch("Prepared node journals changed")
    live = provider.node_metrics(target, attempt.journals)
    if live.keys() != attempt.owner["nodeIds"].keys() or any(
        observed[field] != attempt.cold["kernelEvidence"][name][field]
        for name, observed in live.items()
        for field in ("id", "startedAt", "cgroupIdentity")
    ):
        raise failure.IdentityMismatch("Bounded node lifetime changed")
    uids = {
        node["metadata"]["name"]: node["metadata"]["uid"]
        for node in Repair(provider.lifecycle).observations(target).values()
    }
    if (
        uids.keys() != attempt.owner["nodeIds"].keys()
        or any(not isinstance(uid, str) or not UID.fullmatch(uid) for uid in uids.values())
        or len(set(uids.values())) != len(ROLES)
        or (expected_uids is not None and uids != expected_uids)
    ):
        raise failure.IdentityMismatch("Kubernetes node identity changed")
    return uids


def cold_available(decision: Document) -> dict[str, int]:
    """Recover the pre-reservation free bytes from the cold admission observation."""
    filesystems = decision.get("filesystems")
    if not isinstance(filesystems, list) or not filesystems:
        raise ValueError("Missing cold disk evidence")
    available = {}
    for value in filesystems:
        row = receipt_object(value)
        filesystem = row.get("filesystemId")
        incremental, remaining = row.get("incrementalBytes"), row.get("remainingBytes")
        if (
            not isinstance(filesystem, str)
            or not preparation.DIGEST.fullmatch(filesystem)
            or filesystem in available
            or type(incremental) is not int
            or incremental < 0
            or type(remaining) is not int
            or remaining < 10 * GIB
        ):
            raise ValueError("Invalid cold disk evidence")
        available[filesystem] = incremental + remaining
    return available


def prior_deadline(previous: Document, current: Document) -> int:
    """Reject ambiguous prior intent even after its reported deadline."""
    if any(
        previous.get(key) != current[key]
        for key in ("nonce", "incarnation", "nodeIds", "attemptDirectoryId")
    ):
        raise failure.IdentityMismatch("Earlier staging receipt belongs to a different owner")
    if (
        "kubernetesNodeUids" in previous
        and previous["kubernetesNodeUids"] != current["kubernetesNodeUids"]
    ):
        raise failure.IdentityMismatch("Kubernetes node identity changed since earlier staging")
    if "pendingPull" not in previous:
        return 0
    pending = previous["pendingPull"]
    if not isinstance(pending, dict):
        raise ValueError("Malformed private staging evidence")
    deadline = pending.get("retryAfterMonotonic")
    if type(deadline) is not int or deadline <= 0:
        raise ValueError("Invalid pending-pull deadline")
    if (
        "kubernetesNodeUids" not in previous
        or pending.get("node") not in current["nodeIds"]
        or pending.get("id") != current["nodeIds"][pending["node"]]
    ):
        raise failure.IdentityMismatch("Pending pull does not identify an original node")
    return deadline
