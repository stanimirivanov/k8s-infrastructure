"""Coordinate one measured Argo cycle for the original prepared target."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import select
import stat
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .....capabilities.host_admission.policy import digest
from .....runtime import diagnostics as failure
from ... import runtime
from ...profile import MINIMAL_PROFILE, Target, identity
from .. import bootstrap, image_staging, network, preparation, resource_peaks
from ..image_catalog import expected_images
from . import cli, cycle_process
from .cycle_window import Window

JOURNAL_BYTES = 8 * 1024**2
STATUS_SECONDS = 30
POLL_MARGIN_SECONDS = 5
POLL_SECONDS = 0.1
COLLECTOR_OPEN_SECONDS = 2 * resource_peaks.RECEIPT_SETUP_TIMEOUT + resource_peaks.IDENTITY_TIMEOUT
COLLECTOR_CLOSE_SECONDS = (
    resource_peaks.SAMPLING_GRACE
    + resource_peaks.IDENTITY_TIMEOUT
    + 2 * resource_peaks.RECEIPT_FINAL_TIMEOUT
)


@dataclass(frozen=True)
class Budget:
    """Reserve independent action, approval and sample time in one window."""

    duration: int
    interval: int
    action: int
    approval: int

    @property
    def required(self) -> int:
        # Allow a late opening scan and two post-restore observations so
        # the qualifier can compute native CPU deltas for restored Pods.
        return (
            2 * self.action
            + 3 * STATUS_SECONDS
            + 2 * self.approval
            + 5 * self.interval
            + POLL_MARGIN_SECONDS
        )

    def validate(self) -> None:
        resource_peaks.check_window(self.duration, self.interval)
        if not (10 <= self.action <= 900 and 5 <= self.approval <= 120):
            raise ValueError("Invalid action or approval deadline")
        if self.duration < self.required:
            raise failure.Failure(
                {
                    "category": "inadequate-window",
                    "phase": "window-budget",
                    "minimumDurationSeconds": self.required,
                }
            )


@dataclass(frozen=True)
class Plan:
    """Carry the only input selection permitted for this cycle."""

    attempt: image_staging.Attempt
    checkout: Path
    delegation_path: Path
    original: dict
    staged: dict
    budget: Budget
    evidence: dict


def staged_receipt(path: Path, attempt: image_staging.Attempt) -> dict:
    """Verify evidence from the reviewed Argo staging producer offline."""
    target = attempt.target
    if path.parent != target.state_root or not re.fullmatch(
        r"image-staging-argo-[0-9a-f]{16}\.json", path.name
    ):
        raise ValueError("Select the private staged Argo receipt for this attempt")
    staged = image_staging.receipt_object(preparation.private_json(path))
    artifact = staged.get("stagingArtifactDigest", "")
    images = expected_images("argo")
    binding = image_staging.stage_binding(attempt, "argo", images, artifact)
    uids = image_staging.receipt_object(staged.get("kubernetesNodeUids"))
    node_images = image_staging.receipt_object(staged.get("nodes"))
    worker = f"{target.name}-worker"
    if (
        not preparation.DIGEST.fullmatch(artifact)
        or any(staged.get(key) != value for key, value in binding.items())
        or staged.get("inventoryDigest") != digest(binding)
        or staged.get("status") != "staged"
        or staged.get("execution") != "performed"
        or staged.get("receipt") != str(path)
        or staged.get("installedAcceptance") is not False
        or "pendingPull" in staged
        or uids.keys() != attempt.owner["nodeIds"].keys()
        or any(not image_staging.UID.fullmatch(uid) for uid in uids.values())
        or len(set(uids.values())) != len(uids)
        or set(node_images) != {worker}
        or set(image_staging.receipt_object(node_images[worker])) != set(images["worker"])
    ):
        raise failure.IdentityMismatch("Argo staging receipt differs from the prepared target")
    for image, row in node_images[worker].items():
        observed = image_staging.receipt_object(row)
        if (
            observed.get("repoDigest") != network.repository_digest(image)
            or not preparation.DIGEST.fullmatch(observed.get("configDigest", ""))
            or observed.get("outcome") not in {"already-cached", "pulled"}
        ):
            raise failure.IdentityMismatch("Argo staging receipt has unreviewed image evidence")
    return staged


def plan_cycle(args: argparse.Namespace, budget: Budget) -> Plan:
    """Bind the preview to the original prepared and staged attempt."""
    if args.staging_receipt is None or any((args.request, args.host_id, args.peak_receipt)):
        raise ValueError("Cycle requires staged evidence and uses the original admission inputs")
    target = Target(
        args.consumer, args.docker_context, args.state_root, MINIMAL_PROFILE, args.https_port
    )
    attempt = image_staging.prepared_attempt(target.state_root)
    if attempt.target != target:
        raise failure.IdentityMismatch("Invocation differs from exact prepared selection")
    checkout = Path(attempt.admission["providerCheckout"])
    if not checkout.is_absolute() or checkout.resolve(strict=True) != checkout:
        raise failure.IdentityMismatch("Expected original canonical provider checkout")
    preparation.reviewed_checkout(checkout, attempt.selection)
    staged = staged_receipt(args.staging_receipt, attempt)
    preparation.private_json(args.delegation)
    delegation = cli.delegated_argo_config.load_delegation(args.delegation, target)
    original = image_staging.receipt_object(
        preparation.private_json(cli.receipt_path(target), limit=1024**2)
    )
    lifecycle_binding = {
        **identity(target),
        "schema": cli.SCHEMA,
        "ownerNonce": attempt.owner["nonce"],
        "incarnation": attempt.owner["incarnation"],
        "sourceArtifactDigest": attempt.selection["artifactDigest"],
        "delegationDigest": delegation.digest,
        "phase": "running",
    }
    if any(original.get(key) != value for key, value in lifecycle_binding.items()):
        raise failure.IdentityMismatch("Expected the running original Argo lifecycle receipt")
    binding = {
        "action": "cycle",
        **identity(target),
        "stateRoot": str(target.state_root),
        "providerCheckout": str(checkout),
        "providerRevision": attempt.selection["providerRevision"],
        "artifactDigest": attempt.selection["artifactDigest"],
        "coordinatorArtifactDigest": bootstrap.source_digest(),
        "attemptDirectoryId": staged["attemptDirectoryId"],
        "preparationReceiptDigest": digest(attempt.admission),
        "bootstrapReceiptDigest": digest(attempt.cold),
        "admissionRequestDigest": digest(attempt.request),
        "hostId": attempt.selection["hostId"],
        "ownerNonce": attempt.owner["nonce"],
        "incarnation": attempt.owner["incarnation"],
        "nodeIds": attempt.owner["nodeIds"],
        "kubernetesNodeUids": staged["kubernetesNodeUids"],
        "stagingReceipt": staged["receipt"],
        "stagingReceiptDigest": digest(staged),
        "delegationPath": str(args.delegation),
        "delegationDigest": delegation.digest,
        "originalLifecycleDigest": digest(original),
        "window": {
            "durationSeconds": budget.duration,
            "intervalSeconds": budget.interval,
            "lifecycleTimeoutSeconds": budget.action,
            "approvalTimeoutSeconds": budget.approval,
            "statusTimeoutSeconds": STATUS_SECONDS,
            "minimumDurationSeconds": budget.required,
        },
    }
    return Plan(
        attempt,
        checkout,
        args.delegation,
        original,
        staged,
        budget,
        {**binding, "cycleDigest": digest(binding), "installedAcceptance": False},
    )


def main(args: argparse.Namespace) -> int:
    """Preview or run the measured cycle through the existing Argo CLI."""
    try:
        budget = Budget(
            600 if args.duration_seconds is None else args.duration_seconds,
            10 if args.interval_seconds is None else args.interval_seconds,
            120 if args.timeout_seconds is None else args.timeout_seconds,
            30 if args.approval_seconds is None else args.approval_seconds,
        )
        budget.validate()
        with resource_peaks.operation_limit(90):
            plan = plan_cycle(args, budget)
        if args.execute:
            if (
                args.confirm_target != plan.attempt.target.name
                or args.cycle_digest != plan.evidence["cycleDigest"]
            ):
                raise failure.Failure({"category": "cycle-changed", "phase": "cycle-approval"})
            with redirect_stdout(sys.stderr):
                result = execute(plan)
        else:
            result = {**plan.evidence, "status": "preview", "execution": "not-performed"}
        print(json.dumps(result))
        return int(result["status"] == "incomplete")
    except (Exception, KeyboardInterrupt) as error:
        print(
            json.dumps({"failure": failure.evidence(error, "cycle-plan", "invalid-configuration")})
        )
        return 1


@contextmanager
def cycle_lock(attempt: image_staging.Attempt) -> Iterator[None]:
    """Prevent a second coordinator from collecting against the same target."""
    preparation.verify_directory(attempt.target.state_root, attempt.directory_info)
    directory = image_staging.private_directory(attempt.target.directory)
    path = attempt.target.directory / f"{attempt.target.name}.argo-cycle.lock"
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
            or info.st_size != 0
        ):
            raise ValueError("Expected a private cycle lock")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise failure.Failure(
                {"category": "operation-in-progress", "phase": "cycle-lock"}
            ) from None
        preparation.verify_directory(attempt.target.directory, directory)
        yield
    finally:
        os.close(descriptor)


def lifecycle_record(target: Target, original: dict) -> dict:
    """Read only the exact installation's current private evidence."""
    record = image_staging.receipt_object(
        preparation.private_json(cli.receipt_path(target), limit=1024**2)
    )
    keys = (
        "schema",
        "ownerNonce",
        "incarnation",
        "installation",
        "sourceArtifactDigest",
        "delegationDigest",
        "assetSelectionDigest",
        "controllers",
        "consumerNamespaces",
        "fenceUID",
    )
    if any(record.get(key) != original.get(key) for key in keys):
        raise failure.IdentityMismatch("Argo lifecycle installation changed")
    return record


def verify_preparation_space(plan: Plan) -> None:
    """Check the existing physical account before reserving cycle files."""
    target = plan.attempt.target
    preparation.verify_directory(target.state_root, plan.attempt.directory_info)
    info = image_staging.private_directory(target.directory)
    fd = os.open(target.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if not os.path.samestat(info, os.fstat(fd)):
            raise failure.IdentityMismatch("Private cycle directory changed")
        space = os.fstatvfs(fd)
        # Allow block rounding for the source tree, Git index, lock and
        # retained native files as well as both copies of the cycle journal.
        block = max(64 * 1024, space.f_bsize, space.f_frsize)
        overhead = 8 * 1024**2 + (cycle_process.SOURCE_ENTRIES + 64) * block
        resource_peaks.preparation_account(
            target.directory,
            fd,
            plan.attempt.request,
            plan.evidence["hostId"],
            plan.attempt.cold,
            additional_bytes=cycle_process.SOURCE_BYTES + 2 * JOURNAL_BYTES + overhead,
        )
    finally:
        os.close(fd)


def verify_staging_live(plan: Plan) -> None:
    """Recheck the live original engine, nodes, and contents of the Argo cache."""
    target = plan.attempt.target
    with bootstrap.network_operation(target):
        image_staging.verify_live(plan.attempt, plan.staged["kubernetesNodeUids"])
        for journal in plan.attempt.journals:
            for image, row in plan.staged["nodes"].get(journal["name"], {}).items():
                observed = network.inspect_staged_image(
                    target, journal, image, endpoint=plan.staged["dockerEndpoint"]
                )
                if any(row[key] != value for key, value in observed.items()):
                    raise failure.IdentityMismatch("Live Argo image differs from staged evidence")


def checkpoint(path: Path, record: dict) -> None:
    """Durably replace the bounded journal with an interruptible write."""
    payload = json.dumps(record).encode("utf-8")
    if len(payload) > JOURNAL_BYTES:
        raise ValueError("Cycle journal exceeds its byte bound")
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    pending = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        pending.unlink(missing_ok=True)


def execute(plan: Plan) -> dict:
    """Keep the original receipt and every completed checkpoint privately."""
    target = plan.attempt.target
    cycle_id = str(uuid4())
    path = target.directory / f"{target.name}.argo-cycle.{cycle_id}.json"
    peak = target.directory / f"{target.name}.argo-cycle.{cycle_id}.jsonl"
    record = {
        **plan.evidence,
        "schema": "minimal-argo-cycle.v1",
        "cycleId": cycle_id,
        "status": "in-progress",
        "execution": "performed",
        "cycleReceipt": path.name,
        "peakReceipt": peak.name,
        "step": "live-preflight",
        "originalLifecycle": plan.original,
        "approvals": {},
    }
    # The outer limit also bounds private filesystem work and operator input.
    lifetime = (
        180
        + COLLECTOR_OPEN_SECONDS
        + plan.budget.duration
        + COLLECTOR_CLOSE_SECONDS
        + plan.budget.action
        + 3 * cycle_process.STOP_SECONDS
    )
    with resource_peaks.operation_limit(90):
        verify_preparation_space(plan)
    with cycle_lock(plan.attempt):
        try:
            with resource_peaks.operation_limit(lifetime), ExitStack() as resources:
                checkpoint(path, record)
                with runtime.deadline(90):
                    if (
                        digest(lifecycle_record(target, plan.original))
                        != record["originalLifecycleDigest"]
                    ):
                        raise failure.IdentityMismatch(
                            "Original Argo receipt changed before execution"
                        )
                    verify_staging_live(plan)
                source = resources.enter_context(
                    cycle_process.reviewed_source(
                        plan.checkout, plan.attempt.selection, target.directory
                    )
                )
                run_cycle(plan, source, path, peak, record, resources)
        except (Exception, KeyboardInterrupt) as error:
            record.update(
                status="incomplete",
                failure=failure.evidence(error, record["step"], "incomplete-cycle"),
            )
        try:
            with resource_peaks.operation_limit(5):
                record["latestLifecycle"] = lifecycle_record(target, plan.original)
            if (
                record["status"] == "qualified"
                and digest(record["latestLifecycle"]) != record["qualifiedLifecycleDigest"]
            ):
                raise failure.IdentityMismatch("Lifecycle receipt changed after qualification")
        except (Exception, KeyboardInterrupt) as error:
            record["latestLifecycleFailure"] = failure.evidence(
                error, "lifecycle-evidence", "private-evidence-unavailable"
            )
            if record["status"] == "qualified":
                record.update(status="incomplete", failure=record["latestLifecycleFailure"])
        record["requiresLifecycleInspection"] = record["status"] != "qualified" and bool(
            record.get("pendingAction") or record.get("suspendCompletedAtUnixNs")
        )
        with resource_peaks.operation_limit(5):
            checkpoint(path, record)
    return {
        key: value
        for key, value in record.items()
        if key
        not in {
            "originalLifecycle",
            "latestLifecycle",
            "approvals",
        }
    }


def target_args(target: Target) -> list[str]:
    """Send the same exact target arguments to every native entry point."""
    return [
        "--consumer",
        target.consumer,
        "--docker-context",
        target.docker_context,
        "--state-root",
        str(target.state_root),
        "--https-port",
        str(target.https_port),
        "--confirm-target",
        target.name,
        "--execute",
    ]


def wait_for_child(child: cycle_process.Child, progress) -> tuple[int, dict]:
    """Observe collector progress while awaiting a lifecycle child."""
    while True:
        progress()
        if (result := child.poll()) is not None:
            return result
        time.sleep(POLL_SECONDS)


def run_native(
    plan: Plan,
    source: Path,
    action: str,
    receipt: dict,
    timeout: int,
    progress,
    extra: list[str] | None = None,
) -> dict:
    target = plan.attempt.target
    command = [
        action,
        *target_args(target),
        "--delegation",
        str(plan.delegation_path),
        "--timeout-seconds",
        str(timeout),
        *(extra or []),
    ]
    guard = {"lifecycleDigest": digest(receipt), "nodeUids": plan.staged["kubernetesNodeUids"]}
    with cycle_process.launch(
        source, plan.evidence["artifactDigest"], "minimal_argo", command, timeout, guard=guard
    ) as child:
        result = wait_for_child(child, progress)
    accepted = (0, 1) if action == "qualify" else (0,)
    report = cycle_process.check_result(result, action, accepted=accepted)
    if action == "qualify" and result[0] != 0 and report.get("phase") == "qualified":
        raise failure.Failure({"category": "native-operation-failed", "phase": action})
    if (
        report.get("target") != target.name
        or report.get("incarnation") != plan.attempt.owner["incarnation"]
        or report.get("installedAcceptance") is not False
    ):
        raise failure.Failure({"category": "native-operation-failed", "phase": action})
    return report


def require_status(report: dict, phase: str, receipt: dict) -> None:
    controllers = report.get("controllers", {})
    replicas = receipt.get("restoreReplicas", {})
    if (
        report.get("phase") != phase
        or report.get("workflowAdmission") != ("open" if phase == "running" else "closed")
        or not controllers
        or set(controllers) != set(receipt.get("controllers", {}))
        or set(controllers) != set(replicas)
        or any(
            row.get("observed") is not True
            or replicas[name] != 1
            or row.get("replicas") != (1 if phase == "running" else 0)
            or len(row.get("pods", [])) != row["replicas"]
            for name, row in controllers.items()
        )
    ):
        raise failure.Failure({"category": "lifecycle-not-converged", "phase": "status"})


def approve(descriptor: int, prompt: dict, timeout: int, progress) -> None:
    """Read exactly one bounded approval while supervising the collector."""
    print(json.dumps(prompt), file=sys.stderr, flush=True)
    expected = f"{prompt['action']} {prompt['approvalDigest']}".encode("ascii")
    entered = bytearray()
    end = time.monotonic() + timeout
    while len(entered) <= len(expected):
        progress()
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Cycle approval deadline exhausted")
        ready, _, _ = select.select([descriptor], [], [], min(remaining, POLL_SECONDS))
        if ready:
            key = os.read(descriptor, 1)
            if key == b"\n":
                if entered == expected:
                    return
                break
            if not key:
                break
            entered.extend(key)
    raise failure.Failure({"category": "cancelled", "phase": f"{prompt['action']}-approval"})


def run_cycle(
    plan: Plan, source: Path, path: Path, peak: Path, record: dict, resources: ExitStack
) -> None:
    target = plan.attempt.target
    budget = plan.budget
    admission = [
        "--request",
        str(target.state_root / "admission-request.json"),
        "--host-id",
        plan.evidence["hostId"],
    ]
    record["step"] = "collector-start"
    checkpoint(path, record)
    window = Window(
        peak,
        resources,
        {
            "schema": resource_peaks.SCHEMA,
            "target": target.name,
            "profile": target.profile,
            "installedAcceptance": False,
        },
        {
            "artifactDigest": plan.evidence["artifactDigest"],
            "provider": plan.attempt.cold["sourceProvenance"],
            "requestDigest": plan.evidence["admissionRequestDigest"],
            "bootstrapReceiptDigest": plan.evidence["bootstrapReceiptDigest"],
            "hostId": plan.evidence["hostId"],
            "ownerNonce": plan.evidence["ownerNonce"],
            "incarnation": plan.evidence["incarnation"],
            "nodes": plan.attempt.cold["kernelEvidence"],
        },
        budget.duration,
        budget.interval,
    )
    # The cold kernel evidence also has caps and counters. The collector
    # binds just the lifetime identities for those same original nodes.
    window.provenance["nodes"] = {
        name: {key: row[key] for key in ("id", "startedAt", "cgroupIdentity")}
        for name, row in window.provenance["nodes"].items()
    }
    collector_args = [
        "collect",
        *target_args(target),
        *admission,
        "--receipt",
        str(peak),
        "--duration-seconds",
        str(budget.duration),
        "--interval-seconds",
        str(budget.interval),
    ]
    collector_limit = (
        COLLECTOR_OPEN_SECONDS + budget.duration + COLLECTOR_CLOSE_SECONDS + POLL_MARGIN_SECONDS
    )
    with cycle_process.launch(
        source, plan.evidence["artifactDigest"], "resource_peaks", collector_args, collector_limit
    ) as collector:

        def collecting() -> None:
            window.refresh()
            completed = collector.poll()
            if completed is None and window.result is not None:
                completed = wait_for_child(collector, window.refresh)
            if completed is not None:
                window.refresh()
                window.completed(*completed)
                raise failure.Failure({"category": "inadequate-window", "phase": record["step"]})

        opening_end = (
            time.monotonic() + COLLECTOR_OPEN_SECONDS + 2 * budget.interval + POLL_MARGIN_SECONDS
        )
        while not window.samples:
            collecting()
            if time.monotonic() >= opening_end:
                raise TimeoutError("Opening sample deadline exhausted")
            if not window.samples:
                time.sleep(POLL_SECONDS)
        record.update(
            collectionId=window.collection, openingSampleFinishedAtUnixNs=window.opening()
        )
        latest = run_transitions(plan, source, path, record, window, collecting)
        record["step"] = "collector-completion"
        code, result = wait_for_child(collector, window.refresh)
        window.refresh()
        window.completed(code, result)
        closing = window.closing(record["resumeCompletedAtUnixNs"])
        if len(closing) < 2:
            raise failure.Failure({"category": "incomplete-collection", "phase": "closing-samples"})
        record["closingSampleStartedAtUnixNs"] = closing[0]
        record["postResumeSampleCount"] = len(closing)
        record["samples"] = len(window.samples)
        record["peakReceiptDigest"] = window.final_digest()

    record["step"] = "qualify"
    checkpoint(path, record)
    window.verify_final()
    report = run_native(
        plan,
        source,
        "qualify",
        latest,
        budget.action,
        lambda: None,
        [*admission, "--peak-receipt", str(peak)],
    )
    qualified = report.get("phase") == "qualified" and report.get("reasons") == []
    if isinstance(report.get("qualificationEvidence"), str):
        expected = f"{target.name}.argo-qualification.{window.collection}.json"
        if report["qualificationEvidence"] != expected:
            raise failure.IdentityMismatch("Qualification receipt identity changed")
        record["qualificationReceipt"] = expected
    if not qualified or "qualificationReceipt" not in record:
        raise failure.Failure({"category": "incomplete-qualification", "phase": "qualify"})
    evidence = image_staging.receipt_object(
        preparation.private_json(target.directory / record["qualificationReceipt"], limit=1024**2)
    )
    qualified_lifecycle = digest(latest)
    if (
        evidence.get("phase") != "qualified"
        or evidence.get("lifecycleReceiptDigest") != qualified_lifecycle
        or evidence.get("peakReceiptDigest") != record["peakReceiptDigest"]
        or evidence.get("incarnation") != plan.evidence["incarnation"]
        or evidence.get("installedAcceptance") is not False
        or evidence.get("reasons") != []
    ):
        raise failure.IdentityMismatch("Native qualification receipt differs from the cycle")
    window.verify_final()
    record.update(status="qualified", step="complete", qualifiedLifecycleDigest=qualified_lifecycle)


def run_transitions(
    plan: Plan, source: Path, path: Path, record: dict, window: Window, collecting
) -> dict:
    target = plan.attempt.target
    budget = plan.budget
    closing = 3 * budget.interval + POLL_MARGIN_SECONDS
    window.require_remaining(budget.required - 2 * budget.interval)
    latest = plan.original
    record["step"] = "initial-status"
    observed = run_native(plan, source, "status", latest, STATUS_SECONDS, collecting)
    require_status(observed, "running", latest)
    for action, expected, remaining in (
        ("suspend", "suspended", budget.action + STATUS_SECONDS + budget.approval),
        ("resume", "running", 0),
    ):
        record["step"] = f"{action}-approval"
        action_window = budget.action + STATUS_SECONDS + remaining + closing
        window.require_remaining(budget.approval + action_window)
        prompt = {
            "action": action,
            "target": target.name,
            "incarnation": plan.evidence["incarnation"],
            "installation": latest["installation"],
            "phase": latest["phase"],
            "lifecycleDigest": digest(latest),
            "collectionId": window.collection,
            "cycleId": record["cycleId"],
            "cycleDigest": plan.evidence["cycleDigest"],
            "timeoutSeconds": budget.approval,
        }
        prompt["approvalDigest"] = digest(prompt)
        approve(sys.stdin.fileno(), prompt, budget.approval, collecting)
        collecting()
        window.require_remaining(action_window)
        record["approvals"][action] = {**prompt, "approvedAtUnixNs": time.time_ns()}
        record.update(step=action, pendingAction=action)
        checkpoint(path, record)
        collecting()
        window.require_remaining(action_window)
        previous = latest
        native = run_native(plan, source, action, previous, budget.action, collecting)
        latest = lifecycle_record(target, plan.original)
        history = latest["history"]
        started = history.get(f"{action}StartedAtUnixNs")
        ended = history.get(f"{action}CompletedAtUnixNs")
        lower = (
            record["openingSampleFinishedAtUnixNs"]
            if action == "suspend"
            else record["suspendCompletedAtUnixNs"]
        )
        if (
            latest["phase"] != expected
            or native.get("phase") != expected
            or type(started) is not int
            or type(ended) is not int
            or not lower < started <= ended <= time.time_ns()
            or started < record["approvals"][action]["approvedAtUnixNs"]
            or action == "resume"
            and any(
                history.get(key) != previous["history"].get(key)
                for key in ("suspendStartedAtUnixNs", "suspendCompletedAtUnixNs", "previousPods")
            )
        ):
            raise failure.IdentityMismatch(
                "Lifecycle receipt does not prove the approved transition"
            )
        record.pop("pendingAction")
        record[f"{action}StartedAtUnixNs"] = started
        record[f"{action}CompletedAtUnixNs"] = ended
        record["step"] = f"{action}-status"
        checkpoint(path, record)
        observed = run_native(plan, source, "status", latest, STATUS_SECONDS, collecting)
        require_status(observed, expected, latest)
    return latest
