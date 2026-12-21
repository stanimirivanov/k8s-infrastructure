"""Coordinate one measured Argo cycle for the original prepared target."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import ExitStack, redirect_stdout
from uuid import uuid4

from . import _process
from ._inputs import Document, Inputs
from ._journal import checkpoint, cycle_lock, verify_preparation_space
from ._measure import Session
from ._plan import Budget, Plan, lifecycle_record, plan_cycle, verify_staging_live


class Cycle(Inputs):
    """Preview or execute a cycle with the selected provider and its original lock."""

    def main(self, args: argparse.Namespace) -> int:
        """Preview or run the measured cycle through the existing Argo CLI."""
        failure = self.runtime
        try:
            budget = Budget(
                600 if args.duration_seconds is None else args.duration_seconds,
                10 if args.interval_seconds is None else args.interval_seconds,
                120 if args.timeout_seconds is None else args.timeout_seconds,
                30 if args.approval_seconds is None else args.approval_seconds,
            )
            budget.validate(self)
            with self.staging.operation_limit(90):
                plan = plan_cycle(self, args, budget)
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
            sys.stdout.write(json.dumps(result) + "\n")
            return int(result["status"] == "incomplete")
        except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001  Sanitize failures and retain partial evidence.
            sys.stdout.write(
                json.dumps(
                    {"failure": failure.evidence(error, "cycle-plan", "invalid-configuration")}
                )
                + "\n"
            )
            return 1


def execute(plan: Plan) -> Document:
    """Keep the original receipt and every completed checkpoint privately."""
    inputs = plan.inputs
    failure, digest = inputs.runtime, inputs.digest
    limit = inputs.staging.operation_limit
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
        + inputs.opening_limit
        + plan.budget.duration
        + inputs.closing_limit
        + plan.budget.action
        + 3 * _process.STOP_SECONDS
    )
    with limit(90):
        verify_preparation_space(plan)
    with cycle_lock(plan):
        try:
            with limit(lifetime), ExitStack() as resources:
                checkpoint(path, record)
                with inputs.deadline(90):
                    if (
                        digest(lifecycle_record(inputs, target, plan.original))
                        != record["originalLifecycleDigest"]
                    ):
                        raise failure.IdentityMismatch(
                            "Original Argo receipt changed before execution"
                        )
                    verify_staging_live(plan)
                source = resources.enter_context(
                    _process.reviewed_source(
                        inputs, plan.checkout, plan.attempt.selection, target.directory
                    )
                )
                Session(plan, source, path, record).run(peak, resources)
        except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001  Sanitize failures and retain partial evidence.
            record.update(
                status="incomplete",
                failure=failure.evidence(error, record["step"], "incomplete-cycle"),
            )
        _latest(plan, record)
        with limit(5):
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


def _latest(plan: Plan, record: Document) -> None:
    inputs = plan.inputs
    target = plan.attempt.target
    failure, digest = inputs.runtime, inputs.digest
    limit = inputs.staging.operation_limit
    try:
        with limit(5):
            record["latestLifecycle"] = lifecycle_record(inputs, target, plan.original)
        if (
            record["status"] == "qualified"
            and digest(record["latestLifecycle"]) != record["qualifiedLifecycleDigest"]
        ):
            raise failure.IdentityMismatch("Lifecycle receipt changed after qualification")
    except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001  Sanitize failures and retain partial evidence.
        record["latestLifecycleFailure"] = failure.evidence(
            error, "lifecycle-evidence", "private-evidence-unavailable"
        )
        if record["status"] == "qualified":
            record.update(status="incomplete", failure=record["latestLifecycleFailure"])
    record["requiresLifecycleInspection"] = record["status"] != "qualified" and bool(
        record.get("pendingAction") or record.get("suspendCompletedAtUnixNs")
    )
