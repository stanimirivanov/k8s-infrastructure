"""Require a live collector around both separately approved transitions."""

from __future__ import annotations

import json
import os
import select
import sys
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from . import _process as cycle_process
from ._inputs import Document, Inputs, Progress
from ._journal import checkpoint
from ._plan import POLL_MARGIN_SECONDS, POLL_SECONDS, STATUS_SECONDS, Plan, lifecycle_record
from ._window import Window, WindowSpec

if TYPE_CHECKING:
    from k8s_infrastructure_provider.isolated import Target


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


def wait_for_child(child: cycle_process.Child, progress: Progress) -> tuple[int, Document]:
    """Observe collector progress while awaiting a lifecycle child."""
    while True:
        progress()
        if (result := child.poll()) is not None:
            return result
        time.sleep(POLL_SECONDS)


def require_status(inputs: Inputs, report: Document, phase: str, receipt: Document) -> None:
    failure = inputs.runtime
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


def approve(
    inputs: Inputs, descriptor: int, prompt: Document, timeout: int, progress: Progress
) -> None:
    """Read exactly one bounded approval while supervising the collector."""
    failure = inputs.runtime
    sys.stderr.write(json.dumps(prompt) + "\n")
    sys.stderr.flush()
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


def _open_window(plan: Plan, peak: Path, resources: ExitStack) -> Window:
    target = plan.attempt.target
    resource_peaks = plan.inputs.peaks
    window = Window(
        WindowSpec(
            plan.budget.duration,
            plan.budget.interval,
            resource_peaks.SECOND,
            resource_peaks.MAX_RECEIPT_BYTES,
            plan.inputs.runtime.IdentityMismatch,
            plan.inputs.runtime.Failure,
        ),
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
    )
    # The cold kernel evidence also has caps and counters. The collector
    # binds just the lifetime identities for those same original nodes.
    window.provenance["nodes"] = {
        name: {key: row[key] for key in ("id", "startedAt", "cgroupIdentity")}
        for name, row in window.provenance["nodes"].items()
    }
    return window


@dataclass(frozen=True)
class Session:
    """Supervise a single approved attempt and its private evidence."""

    plan: Plan
    source: Path
    path: Path
    record: Document

    @property
    def worker(self) -> cycle_process.Worker:
        return cycle_process.Worker(
            self.source, self.plan.evidence["artifactDigest"], self.plan.inputs
        )

    def run_native(
        self,
        action: str,
        receipt: Document,
        progress: Progress,
        extra: list[str] | None = None,
    ) -> Document:
        plan = self.plan
        timeout = STATUS_SECONDS if action == "status" else plan.budget.action
        failure, digest = plan.inputs.runtime, plan.inputs.digest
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
            self.worker, "minimal_argo", command, timeout, guard=guard
        ) as child:
            result = wait_for_child(child, progress)
        accepted = (0, 1) if action == "qualify" else (0,)
        report = cycle_process.check_result(plan.inputs, result, action, accepted=accepted)
        if action == "qualify" and result[0] != 0 and report.get("phase") == "qualified":
            raise failure.Failure({"category": "native-operation-failed", "phase": action})
        if (
            report.get("target") != target.name
            or report.get("incarnation") != plan.attempt.owner["incarnation"]
            or report.get("installedAcceptance") is not False
        ):
            raise failure.Failure({"category": "native-operation-failed", "phase": action})
        return report

    def run(self, peak: Path, resources: ExitStack) -> None:
        plan, path, record = self.plan, self.path, self.record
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
        window = _open_window(plan, peak, resources)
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
            plan.inputs.opening_limit
            + budget.duration
            + plan.inputs.closing_limit
            + POLL_MARGIN_SECONDS
        )
        with cycle_process.launch(
            self.worker, "resource_peaks", collector_args, collector_limit
        ) as collector:
            latest = self._observe(collector, window)
        self._qualify(window, latest, admission)

    def _observe(self, collector: cycle_process.Child, window: Window) -> Document:
        plan, record = self.plan, self.record
        failure = plan.inputs.runtime

        def collecting() -> None:
            window.refresh()
            completed = collector.poll()
            if completed is None and window.result is not None:
                completed = wait_for_child(collector, window.refresh)
            if completed is not None:
                window.refresh()
                window.completed(*completed)
                raise failure.Failure({"category": "inadequate-window", "phase": record["step"]})

        self._opening(window, collecting)
        latest = self.run_transitions(window, collecting)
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

        return latest

    def _qualify(self, window: Window, latest: Document, admission: list[str]) -> None:
        plan, path, record = self.plan, self.path, self.record
        target = plan.attempt.target
        failure, digest = plan.inputs.runtime, plan.inputs.digest
        record["step"] = "qualify"
        checkpoint(path, record)
        window.verify_final()
        report = self.run_native(
            "qualify",
            latest,
            lambda: None,
            [*admission, "--peak-receipt", str(window.path)],
        )
        qualified = report.get("phase") == "qualified" and report.get("reasons") == []
        if isinstance(report.get("qualificationEvidence"), str):
            expected = f"{target.name}.argo-qualification.{window.collection}.json"
            if report["qualificationEvidence"] != expected:
                raise failure.IdentityMismatch("Qualification receipt identity changed")
            record["qualificationReceipt"] = expected
        if not qualified or "qualificationReceipt" not in record:
            raise failure.Failure({"category": "incomplete-qualification", "phase": "qualify"})
        evidence = plan.inputs.images.receipt_object(
            plan.inputs.preparation.private_json(
                target.directory / record["qualificationReceipt"], limit=1024**2
            )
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
        record.update(
            status="qualified", step="complete", qualifiedLifecycleDigest=qualified_lifecycle
        )

    def run_transitions(self, window: Window, collecting: Progress) -> Document:
        plan, path, record = self.plan, self.path, self.record
        failure = plan.inputs.runtime
        target, budget = plan.attempt.target, plan.budget
        closing = 3 * budget.interval + POLL_MARGIN_SECONDS
        window.require_remaining(budget.required - 2 * budget.interval)
        latest = plan.original
        record["step"] = "initial-status"
        self._status(latest, "running", collecting)
        for action, expected, remaining in (
            ("suspend", "suspended", budget.action + STATUS_SECONDS + budget.approval),
            ("resume", "running", 0),
        ):
            record["step"] = f"{action}-approval"
            action_window = budget.action + STATUS_SECONDS + remaining + closing
            window.require_remaining(budget.approval + action_window)
            prompt = self._prompt(action, latest, window)
            approve(plan.inputs, sys.stdin.fileno(), prompt, budget.approval, collecting)
            collecting()
            window.require_remaining(action_window)
            record["approvals"][action] = {**prompt, "approvedAtUnixNs": time.time_ns()}
            record.update(step=action, pendingAction=action)
            checkpoint(path, record)
            collecting()
            window.require_remaining(action_window)
            previous = latest
            native = self.run_native(action, previous, collecting)
            if native.get("phase") != expected:
                raise failure.IdentityMismatch(
                    "Lifecycle receipt does not prove the approved transition"
                )
            latest = lifecycle_record(plan.inputs, target, plan.original)
            self._transition(action, expected, latest, previous)
            record["step"] = f"{action}-status"
            checkpoint(path, record)
            self._status(latest, expected, collecting)
        return latest

    def _transition(self, action: str, expected: str, latest: Document, previous: Document) -> None:
        record, failure = self.record, self.plan.inputs.runtime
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

    def _opening(self, window: Window, collecting: Progress) -> None:
        plan, record = self.plan, self.record
        budget = plan.budget
        opening_end = (
            time.monotonic() + plan.inputs.opening_limit + 2 * budget.interval + POLL_MARGIN_SECONDS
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

    def _prompt(self, action: str, latest: Document, window: Window) -> Document:
        plan, record = self.plan, self.record
        budget, target, digest = plan.budget, plan.attempt.target, plan.inputs.digest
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
        return prompt

    def _status(self, latest: Document, expected: str, collecting: Progress) -> None:
        observed = self.run_native("status", latest, collecting)
        require_status(self.plan.inputs, observed, expected, latest)
