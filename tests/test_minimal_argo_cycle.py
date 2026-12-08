"""Exercise bounded coordination at the public minimal-demo Argo CLI."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import minimal_argo
from scripts.capabilities.host_admission.policy import digest
from scripts.providers.local_kind.minimal_demo.argo import cycle, cycle_process, cycle_window
from tests import test_minimal_staging as staging_fixture


class MeasuredArgoCycleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def cycle(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = minimal_argo.main(
                [
                    "cycle",
                    "--consumer",
                    "qual-cycle",
                    "--docker-context",
                    "default",
                    "--state-root",
                    str(self.root),
                    "--https-port",
                    "18443",
                    "--delegation",
                    str(self.root / "delegation.json"),
                    "--staging-receipt",
                    str(self.root / "image-staging-argo-0000000000000000.json"),
                    *args,
                ]
            )
        return code, json.loads(output.getvalue())

    def test_refuses_a_short_window_before_reading_inputs_or_starting_children(self):
        code, result = self.cycle("--duration-seconds", "30", "--interval-seconds", "3")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "inadequate-window")
        self.assertEqual(list(self.root.iterdir()), [])


class CycleProvider:
    """Produce native-shaped evidence at the provider process boundary."""

    def __init__(self, case, staged, original):
        self.case = case
        self.staged = staged
        self.cold = json.loads(
            staging_fixture.bootstrap.artifact_path(staged.target, "bootstrap.json").read_text()
        )
        self.admission = json.loads((staged.attempt / "admission.json").read_text())
        self.target = staged.target
        self.original = original
        self.clock = 100000
        self.start = self.clock
        self.duration = 600
        self.interval = 10
        self.count = 0
        self.collection = "40000000-0000-0000-0000-000000000001"
        self.commands = []
        self.approvals = []
        self.mode = "qualified"
        self.stopped = False
        self.peak = None
        self.completed = False

    def time_ns(self):
        return self.clock * 10**9

    def monotonic(self):
        return self.clock

    def sleep(self, seconds):
        self.clock += max(1, int(seconds))

    def write(self, kind, **record):
        assert self.peak is not None
        with self.peak.open("a", encoding="utf-8") as handle:
            self.peak.chmod(0o600)
            handle.write(
                json.dumps(
                    {
                        "schema": "resource-peaks.v1",
                        "target": self.target.name,
                        "profile": self.target.profile,
                        "installedAcceptance": False,
                        "collectionId": self.collection,
                        "record": kind,
                        **record,
                    }
                )
                + "\n"
            )

    def poll(self):
        while (
            self.count
            <= (self.clock - self.start) // self.interval
            <= self.duration // self.interval
        ):
            if self.mode == "incomplete" and self.count == self.duration // self.interval:
                break
            elapsed = self.count * self.interval * 10**9
            self.write(
                "sample", index=self.count, startedElapsedNs=elapsed, finishedElapsedNs=elapsed
            )
            self.count += 1
        if self.clock - self.start >= self.duration:
            state = "incomplete"
            if not self.completed:
                self.write(
                    "result",
                    state=state,
                    sampleCount=self.count,
                    windowEndElapsedNs=(self.count - 1) * self.interval * 10**9,
                )
                self.completed = True
            return 1, {"state": state, "collectionId": self.collection, "sampleCount": self.count}
        return None

    @contextlib.contextmanager
    def launch(self, source, artifact, module, args, timeout, *, guard=None):
        self.case.assertEqual(artifact, self.staged.selection["artifactDigest"])
        self.case.assertEqual(args[args.index("--confirm-target") + 1], self.target.name)
        action = args[0]
        self.commands.append(action)
        if module == "resource_peaks":
            self.case.assertEqual(action, "collect")
            self.case.assertEqual(
                args[args.index("--request") + 1],
                str(self.staged.attempt / "admission-request.json"),
            )
            self.peak = Path(args[args.index("--receipt") + 1])
            self.write("start", createdAtUnixNs=self.time_ns())
            self.write(
                "window",
                **{
                    "windowStartUnixNs": self.time_ns(),
                    "requestedDurationSeconds": self.duration,
                    "intervalSeconds": self.interval,
                    "artifactDigest": artifact,
                    "provider": self.cold["sourceProvenance"],
                    "requestDigest": self.admission["requestDigest"],
                    "bootstrapReceiptDigest": digest(self.cold),
                    "hostId": self.staged.selection["hostId"],
                    "ownerNonce": self.staged.owner["nonce"],
                    "incarnation": self.staged.owner["incarnation"],
                    "nodes": self.cold["kernelEvidence"],
                },
            )
            try:
                yield self
            finally:
                self.stopped = True
            return

        path = minimal_argo.receipt_path(self.target)
        current = json.loads(path.read_text(encoding="utf-8"))
        assert guard is not None
        self.case.assertEqual(guard["lifecycleDigest"], digest(current))
        if action in {"suspend", "resume"}:
            self.case.assertGreater(self.count, 0)
            self.case.assertEqual(self.approvals[-1]["action"], action)
            self.sleep(1)
            started = self.time_ns()
            self.sleep(1)
            history = {} if action == "suspend" else current["history"]
            current["history"] = {**history, f"{action}StartedAtUnixNs": started}
            if self.mode == "interruption" and action == "suspend":
                current["phase"] = "suspending"
                self.staged.write(path, current)
                yield SimpleNamespace(poll=lambda: (1, {"failure": {"category": "timeout"}}))
                return
            current["history"][f"{action}CompletedAtUnixNs"] = self.time_ns()
            current["phase"] = "suspended" if action == "suspend" else "running"
            self.staged.write(path, current)
        running = current["phase"] == "running"
        outcome = {
            "target": self.target.name,
            "incarnation": current["incarnation"],
            "phase": current["phase"],
            "installedAcceptance": False,
            "workflowAdmission": "open" if running else "closed",
            "controllers": {
                "argo-server": {
                    "observed": True,
                    "replicas": int(running),
                    "pods": ["pod"] if running else [],
                }
            },
        }
        if action == "qualify":
            self.case.assertTrue(self.completed)
            name = f"{self.target.name}.argo-qualification.{self.collection}.json"
            outcome.update(phase="qualified", reasons=[], qualificationEvidence=name)
            self.staged.write(
                self.target.directory / name,
                {**outcome, "lifecycleReceiptDigest": digest(current)},
            )
        yield SimpleNamespace(poll=lambda: (0, outcome))

    def approve(self, descriptor, prompt, timeout, progress):
        progress()
        self.approvals.append(prompt)
        if self.mode == "cancelled" and prompt["action"] == "resume":
            raise KeyboardInterrupt


class ExecutedArgoCycleTests(unittest.TestCase):
    def run_cycle(self, mode):
        staged = staging_fixture.ReviewedImageStagingTests()
        self.addCleanup(staged.doCleanups)
        staged.setUp()
        args, original = staged.cycle_args()
        original.update(
            controllers={"argo-server": {"uid": "controller"}}, restoreReplicas={"argo-server": 1}
        )
        staged.write(minimal_argo.receipt_path(staged.target), original)
        provider = CycleProvider(self, staged, original)
        provider.mode = mode
        self.enterContext(
            patch.object(
                cycle_process, "reviewed_source", return_value=contextlib.nullcontext(staged.root)
            )
        )
        self.enterContext(patch.object(cycle_process, "launch", side_effect=provider.launch))
        self.enterContext(patch.object(cycle, "time", provider))
        self.enterContext(patch.object(cycle_window, "time", provider))
        self.enterContext(patch.object(cycle, "approve", side_effect=provider.approve))
        self.enterContext(patch.object(cycle.resource_peaks, "preparation_account"))
        code, preview = staged.invoke_cycle(args)
        self.assertEqual(code, 0)
        code, result = staged.invoke_cycle(
            [
                *args,
                "--execute",
                "--confirm-target",
                staged.target.name,
                "--cycle-digest",
                preview["cycleDigest"],
            ]
        )
        journal = staged.target.directory / result["cycleReceipt"]
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        receipt = json.loads(journal.read_text(encoding="utf-8"))
        self.assertEqual(receipt["originalLifecycle"], original)
        self.assertTrue(provider.stopped, result)
        return code, result, receipt, provider

    def test_runs_one_collector_with_two_approvals_and_qualifies_the_scoped_cycle(self):
        code, result, receipt, provider = self.run_cycle("qualified")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["status"], "qualified")
        self.assertEqual(
            provider.commands,
            ["collect", "status", "suspend", "status", "resume", "status", "qualify"],
        )
        self.assertNotEqual(
            receipt["approvals"]["suspend"]["approvalDigest"],
            receipt["approvals"]["resume"]["approvalDigest"],
        )
        self.assertLess(
            result["openingSampleFinishedAtUnixNs"],
            receipt["latestLifecycle"]["history"]["suspendStartedAtUnixNs"],
        )
        self.assertLess(result["resumeCompletedAtUnixNs"], result["closingSampleStartedAtUnixNs"])

    def test_missing_final_sample_does_not_run_the_qualifier(self):
        code, result, _, provider = self.run_cycle("incomplete")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "incomplete-collection")
        self.assertNotIn("qualify", provider.commands)
        self.assertTrue(provider.peak.exists())

    def test_cancellation_after_suspend_preserves_the_original_and_stopped_state(self):
        code, result, receipt, provider = self.run_cycle("cancelled")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "cancelled")
        self.assertTrue(result["requiresLifecycleInspection"])
        self.assertEqual(receipt["latestLifecycle"]["phase"], "suspended")
        self.assertEqual(provider.commands, ["collect", "status", "suspend", "status"])

    def test_interrupted_suspend_preserves_both_receipts_and_never_resumes(self):
        code, result, receipt, provider = self.run_cycle("interruption")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "timeout")
        self.assertEqual(receipt["pendingAction"], "suspend")
        self.assertTrue(result["requiresLifecycleInspection"])
        self.assertEqual(receipt["latestLifecycle"]["phase"], "suspending")
        self.assertEqual(receipt["originalLifecycle"]["history"], {"prior": "retained"})
        self.assertEqual(provider.commands, ["collect", "status", "suspend"])
