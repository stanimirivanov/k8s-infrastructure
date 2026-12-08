"""Stage reviewed provider qualification images on the original capped nodes."""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import time
from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path

from ....capabilities.host_admission import observation as host
from ....capabilities.host_admission.policy import GIB, digest
from ....local_kind import ROOT, normalize_state_root
from ....runtime import diagnostics as failure
from .. import lifecycle, runtime, state
from ..capacity.cli import observations
from ..profile import MINIMAL_PROFILE, Target, identity
from . import bootstrap, docker, network, preparation, resource_peaks
from .image_catalog import PHASES, ROLES, expected_images

UID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
REFERENCE = re.compile(
    r"[a-z0-9][a-z0-9.-]*\.[a-z0-9.-]+/"
    r"[a-z0-9]+(?:[._/-][a-z0-9]+)*:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
    r"@sha256:[a-f0-9]{64}"
)


def inventory(path: Path, phase: str) -> dict[str, list[str]]:
    """Read the exact role-indexed inventory provided for review."""
    with failure.phase("phase-inventory", "invalid-inventory"):
        value = preparation.private_json(path, limit=8192)
        if (
            phase not in PHASES
            or not isinstance(value, dict)
            or set(value) != set(ROLES)
            or any(not isinstance(refs, list) or len(refs) > 16 for refs in value.values())
        ):
            raise ValueError("Unexpected qualification image inventory or node placement")
        for refs in value.values():
            if any(
                not isinstance(ref, str) or len(ref) > 256 or not REFERENCE.fullmatch(ref)
                for ref in refs
            ):
                raise failure.Failure(
                    {"phase": "phase-inventory", "category": "unreviewed-image-digest"}
                )
            if len(set(refs)) != len(refs):
                raise ValueError("Repeated qualification image reference")
        images = {role: sorted(refs) for role, refs in value.items()}
        if images != expected_images(phase):
            raise failure.Failure(
                {"phase": "phase-inventory", "category": "unreviewed-image-digest"}
            )
        return images


@dataclass(frozen=True)
class Attempt:
    """Hold verified preparation, ownership and cold-bootstrap evidence."""

    target: Target
    directory_info: os.stat_result
    selection: dict
    request: dict
    admission: dict
    owner: dict
    cold: dict
    journals: list[dict]


def private_directory(path: Path) -> os.stat_result:
    canonical = normalize_state_root(path)
    descriptor = os.open(canonical, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(descriptor)
        preparation.verify_directory(path, info)
        return info
    finally:
        os.close(descriptor)


def prepared_attempt(path: Path) -> Attempt:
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
        or path.is_relative_to(ROOT)
    ):
        raise failure.IdentityMismatch("Expected a disposable private preparation attempt")
    private_directory(target.directory)
    request = preparation.request_for(selection, target)
    if preparation.private_json(path / "admission-request.json") != request:
        raise failure.IdentityMismatch("Prepared admission request changed")
    prepared = receipt_object(preparation.private_json(path / "admission.json"))
    preparation_admission = receipt_object(prepared.get("admission"))
    target_identity = identity(target)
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

    owner = state.load(target)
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
    allocatable = receipt_object(cold.get("allocatable"))
    for node in receipt_object(allocatable.get("nodes")).values():
        receipt_object(node)
    bootstrap.check_allocatable(allocatable, target, owner["incarnation"])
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
    preparation.verify_directory(path, directory_info)
    return Attempt(target, directory_info, selection, request, prepared, owner, cold, journals)


def receipt_object(value: object) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Malformed private staging evidence")
    return value


def read_journals(target: Target) -> list[dict]:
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
    selected: Attempt, phase: str, images: dict[str, list[str]], staging_artifact: str
) -> dict:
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
        **identity(selected.target),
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


def stage_images(
    attempt: Path, phase: str, inventory_path: Path, *, approved_digest: str | None
) -> dict:
    """Preview or execute one separately authorized qualification image phase."""
    images = inventory(inventory_path, phase)
    with failure.phase("attempt-binding", "identity-mismatch"):
        selected = prepared_attempt(attempt)
        binding = stage_binding(selected, phase, images, bootstrap.source_digest())
        result = {**binding, "inventoryDigest": digest(binding), "installedAcceptance": False}
    if approved_digest is None:
        return {**result, "status": "preview", "execution": "not-performed"}
    if (
        not preparation.DIGEST.fullmatch(approved_digest)
        or approved_digest != result["inventoryDigest"]
    ):
        raise failure.Failure({"phase": "phase-inventory", "category": "inventory-changed"})
    return execute(selected, result)


def verify_live(attempt: Attempt, expected_uids: dict | None = None) -> dict[str, str]:
    """Recheck the prepared host and both original nodes without requiring CNI."""
    target, selection = attempt.target, attempt.selection
    if host.host_id() != selection["hostId"]:
        raise failure.IdentityMismatch("Reviewed host boot changed")
    preparation.verify_daemon(target, selection)
    if lifecycle.owned(target, require_ready=False) != attempt.owner:
        raise failure.IdentityMismatch("Prepared owner record changed")
    if read_journals(target) != attempt.journals:
        raise failure.IdentityMismatch("Prepared node journals changed")
    live = bootstrap.node_metrics(target, attempt.journals)
    if live.keys() != attempt.owner["nodeIds"].keys() or any(
        observed[field] != attempt.cold["kernelEvidence"][name][field]
        for name, observed in live.items()
        for field in ("id", "startedAt", "cgroupIdentity")
    ):
        raise failure.IdentityMismatch("Bounded node lifetime changed")
    uids = {
        node["metadata"]["name"]: node["metadata"]["uid"] for node in observations(target).values()
    }
    if (
        any(not isinstance(uid, str) or not UID.fullmatch(uid) for uid in uids.values())
        or len(set(uids.values())) != len(ROLES)
        or (expected_uids is not None and uids != expected_uids)
    ):
        raise failure.IdentityMismatch("Kubernetes node identity changed")
    return uids


def cold_available(decision: dict) -> dict[str, int]:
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


def verify_node_image_store(attempt: Attempt, journal: dict, roots: list[Path]) -> int:
    """Resolve the kind node's writable /var volume on the Docker host."""
    mounts = json.loads(
        network.docker_at_endpoint(
            attempt.selection["dockerEndpoint"],
            ["inspect", "--type", "container", "--format", "{{json .Mounts}}", journal["id"]],
        )
    )
    if not isinstance(mounts, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("Destination"), str) for row in mounts
    ):
        raise ValueError("Malformed node volume inventory")
    containerd = Path("/var/lib/containerd")
    candidates = [
        row
        for row in mounts
        if containerd.is_relative_to(Path(row["Destination"]))
        or Path(row["Destination"]).is_relative_to(containerd)
    ]
    if len(candidates) != 1:
        raise ValueError("Expected one native kind /var mount for containerd")
    mount = candidates[0]
    name, source = mount.get("Name"), mount.get("Source")
    if (
        mount["Destination"] != "/var"
        or mount.get("Type") != "volume"
        or mount.get("Driver") != "local"
        or mount.get("RW") is not True
        or not isinstance(name, str)
        or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name)
        or not isinstance(source, str)
        or not any(Path(source) == root / "volumes" / name / "_data" for root in roots)
    ):
        raise ValueError("Expected the Docker-owned local kind volume")
    path = host.ordinary_path(source)
    host.physical_filesystem(path)
    return path.stat().st_dev


def verify_staging_budget(attempt: Attempt, result: dict) -> None:
    """Check the reviewed physical stores, aggregate disk guard and tooling scope."""
    target, selection, request = attempt.target, attempt.selection, attempt.request
    boot = selection["hostId"]
    preparation.verify_scope(selection, host.memory_observation(request))
    stores = bootstrap.physical_engine(target, selection["dockerEndpoint"])
    bootstrap.verify_stores(request, None, stores)
    paths = {item["id"]: host.ordinary_path(item["path"]) for item in request["disk"]}
    if (
        preparation.store_ids(boot, stores) != attempt.admission.get("dockerStoreIds")
        or {key: preparation.physical_id(boot, path) for key, path in paths.items()}
        != selection["diskPhysicalIds"]
    ):
        raise failure.IdentityMismatch("Reviewed disk identity changed")
    allowance: dict[int, int] = {}
    for item in request["disk"]:
        if item["category"] == "images" and item["limitBytes"] > 0:
            device = paths[item["id"]].stat().st_dev
            allowance[device] = allowance.get(device, 0) + item["limitBytes"]
    with failure.phase("image-store", "unsupported-storage"):
        image_devices = {
            verify_node_image_store(attempt, journal, stores["retained"])
            for journal in attempt.journals
        }
        if not image_devices <= allowance.keys():
            raise ValueError("Kind node image store has no approved image filesystem account")
    decision = attempt.cold["admission"]
    available = network.disk_floor(request, boot, decision)
    baseline = cold_available(decision)
    budgets = {}
    for device in image_devices:
        filesystem = digest([boot, device])
        budgets[filesystem] = {
            "coldAvailableBytes": baseline[filesystem],
            "currentAvailableBytes": available[filesystem],
            "imageAllowanceBytes": allowance[device],
            "freeSpaceReductionBytes": max(0, baseline[filesystem] - available[filesystem]),
        }
    result["imageFilesystemBudget"] = budgets
    if any(row["freeSpaceReductionBytes"] > row["imageAllowanceBytes"] for row in budgets.values()):
        raise ValueError("Shared filesystem reduction exceeds the reviewed image allowance")
    if host.mem_available() < 4 * GIB:
        raise ValueError("Host memory fell below the reviewed floor")


def execute(attempt: Attempt, result: dict) -> dict:
    """Serialize stage execution and preserve an independent receipt per invocation."""
    target = attempt.target
    with failure.phase("phase-receipt", "private-evidence-unavailable"):
        directory = attempt.directory_info
        preparation.verify_directory(target.state_root, directory)
        descriptor = os.open(target.state_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if not os.path.samestat(directory, os.fstat(descriptor)):
                raise failure.IdentityMismatch("Prepared attempt directory changed")
            name = f"image-staging-{result['phase']}-{secrets.token_hex(8)}.json"
            path = Path(f"/proc/self/fd/{descriptor}") / name
            result.update(
                status="in-progress",
                execution="performed",
                receipt=str(target.state_root / name),
                startedAt=int(time.time()),
                nodes={},
            )
            docker.write_receipt(path, result)
            run_stage(attempt, result, path, directory)
        finally:
            os.close(descriptor)
    return result


def run_stage(attempt: Attempt, result: dict, path: Path, directory: os.stat_result) -> None:
    try:
        # Docker progress goes to stderr so stdout remains a single result.
        with redirect_stdout(sys.stderr), resource_peaks.operation_limit(900):
            with failure.phase("target-lock", "operation-in-progress"):
                lock = bootstrap.network_operation(attempt.target)
                with lock:
                    with failure.phase("live-identity", "identity-mismatch"):
                        preparation.verify_directory(attempt.target.state_root, directory)
                        result["kubernetesNodeUids"] = verify_live(attempt)
                    with failure.phase("staging-budget", "resource-floor"):
                        verify_staging_budget(attempt, result)
                    with failure.phase("prior-phase-receipts", "private-evidence-unavailable"):
                        retry_after = earlier_pull_deadline(attempt, result, path)
                    stage_inventory(attempt, result, path, directory, retry_after=retry_after)
        result["status"] = "staged"
    except (Exception, KeyboardInterrupt) as error:
        result.update(status="incomplete", failure=failure.evidence(error, "image-staging"))
    result["finishedAt"] = int(time.time())
    docker.write_receipt(path, result)


def in_cache(attempt: Attempt, journal: dict, image: str) -> bool:
    # A failed inspecti also represents an unavailable CRI, so it cannot
    # authorize a pull. Require an affirmative inventory read first.
    response = network.image_command(
        attempt.target,
        journal["id"],
        [*network.CRI_IMAGE, "images", "-o", "json"],
        endpoint=attempt.selection["dockerEndpoint"],
    )
    records = json.loads(response)["images"]
    if not isinstance(records, list) or len(records) > 256:
        raise ValueError("Malformed or oversized node image inventory")
    expected = network.repository_digest(image)
    tag = image.split("@", 1)[0]
    matches = []
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("Malformed CRI image entry")
        digests, tags = row.get("repoDigests", []), row.get("repoTags", [])
        if (
            not isinstance(digests, list)
            or not isinstance(tags, list)
            or any(not isinstance(ref, str) for ref in [*digests, *tags])
        ):
            raise ValueError("Malformed CRI image references")
        if expected in digests or tag in tags:
            matches.append(expected in digests)
    if matches and matches != [True]:
        raise failure.Failure({"phase": "image-cache", "category": "unreviewed-image-digest"})
    return bool(matches)


def earlier_pull_deadline(attempt: Attempt, result: dict, path: Path) -> int:
    """Retain prior evidence and detect an in-node pull that may still run."""
    latest = 0
    phase_pattern = "|".join(PHASES)
    for prior in attempt.target.state_root.glob("image-staging-*.json"):
        if prior.name == path.name or not re.fullmatch(
            rf"image-staging-({phase_pattern})-[0-9a-f]{{16}}\.json", prior.name
        ):
            continue
        runtime.remaining_timeout()
        previous = receipt_object(preparation.private_json(prior))
        if (
            previous.get("nonce") != result["nonce"]
            or previous.get("incarnation") != result["incarnation"]
        ):
            raise failure.IdentityMismatch("Earlier staging receipt belongs to a different owner")
        if (
            "kubernetesNodeUids" in previous
            and previous["kubernetesNodeUids"] != result["kubernetesNodeUids"]
        ):
            raise failure.IdentityMismatch("Kubernetes node identity changed since earlier staging")
        if "pendingPull" in previous:
            pending = receipt_object(previous["pendingPull"]).get("retryAfterMonotonic")
            if type(pending) is not int or pending < 0:
                raise ValueError("Invalid pending-pull deadline")
            latest = max(latest, pending)
    return latest


def stage_inventory(
    attempt: Attempt,
    result: dict,
    path: Path,
    directory: os.stat_result,
    *,
    retry_after: int,
) -> None:
    target, selection = attempt.target, attempt.selection
    endpoint = selection["dockerEndpoint"]
    for journal in attempt.journals:
        role, node = journal["role"], journal["name"]
        for image in result["images"][role]:
            with failure.phase("image-cache", "invalid-runtime-inventory"):
                cached = in_cache(attempt, journal, image)
            if not cached:
                if time.monotonic() < retry_after:
                    raise failure.Failure(
                        {"phase": "image-pull", "category": "earlier-pull-pending"}
                    )
                with failure.phase("staging-budget", "resource-floor"):
                    verify_staging_budget(attempt, result)
                with failure.phase("live-identity", "identity-mismatch"):
                    preparation.verify_directory(target.state_root, directory)
                    verify_live(attempt, result["kubernetesNodeUids"])
                with failure.phase("image-pull", "dependency-failure"):
                    pull_image(attempt, journal, image, result, path)
            with failure.phase("image-readback", "unreviewed-image-digest"):
                observed = network.inspect_staged_image(target, journal, image, endpoint=endpoint)
                observed["outcome"] = "already-cached" if cached else "pulled"
            result["nodes"].setdefault(node, {})[image] = observed
            result.pop("pendingPull", None)
            docker.write_receipt(path, result)
            if not cached:
                with failure.phase("staging-budget", "resource-floor"):
                    verify_staging_budget(attempt, result)
    with failure.phase("live-identity", "identity-mismatch"):
        preparation.verify_directory(target.state_root, directory)
        verify_live(attempt, result["kubernetesNodeUids"])
    with failure.phase("staging-budget", "resource-floor"):
        verify_staging_budget(attempt, result)


def pull_image(attempt: Attempt, journal: dict, image: str, result: dict, path: Path) -> None:
    target, selection = attempt.target, attempt.selection
    with runtime.deadline(15):
        preparation.verify_daemon(target, selection)
    seconds = min(120, runtime.remaining_timeout() - 12)
    if seconds <= 0:
        raise TimeoutError("Insufficient time for bounded image staging")
    # Allow for a late in-node launch before the client deadline plus
    # the in-node timeout and kill grace. The receipt precedes execution.
    retry_delay = 2 * seconds + 20
    recorded_at = time.monotonic()
    result["pendingPull"] = {
        "node": journal["name"],
        "id": journal["id"],
        "image": image,
        "retryAfter": int(time.time()) + retry_delay,
        "retryAfterMonotonic": int(recorded_at) + retry_delay,
    }
    docker.write_receipt(path, result)
    if time.monotonic() - recorded_at > 4:
        raise TimeoutError("Insufficient retry horizon after persisting pull intent")
    # Pin the physical endpoint after verifying the named Docker context.
    # An in-node timeout still applies if the outer Docker client exits.
    with runtime.deadline(seconds + 10):
        try:
            network.image_command(
                target,
                journal["id"],
                [
                    "timeout",
                    "--signal=TERM",
                    "--kill-after=5s",
                    f"{seconds}s",
                    *network.CRI_IMAGE,
                    "pull",
                    image,
                ],
                endpoint=selection["dockerEndpoint"],
            )
        except subprocess.CalledProcessError as error:
            if error.returncode in {124, 137}:
                raise TimeoutError("In-node staging deadline exhausted") from None
            raise
