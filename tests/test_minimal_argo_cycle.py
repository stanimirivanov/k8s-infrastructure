"""Exercise bounded coordination at the public minimal-demo Argo CLI."""

import contextlib
import fcntl
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import minimal_argo
from scripts.providers.local_kind.minimal_demo.argo import cycle as adapter
from src.k8s_infrastructure_qualification import argo_cycle
from src.k8s_infrastructure_qualification.argo_cycle import (
    _measure as cycle,
)
from src.k8s_infrastructure_qualification.argo_cycle import (
    _process as cycle_process,
)
from src.k8s_infrastructure_qualification.argo_cycle import (
    _window as cycle_window,
)
from tests import test_minimal_staging as staging_fixture
from tests.fixtures.argo_cycle import CycleProvider


class MeasuredArgoCycleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def cycle(self, *args):
        self.assertIsInstance(adapter.main.__self__, argo_cycle.Cycle)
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

    def test_preview_refuses_unrelated_or_changed_inputs(self):
        staged = staging_fixture.ReviewedImageStagingTests()
        self.addCleanup(staged.doCleanups)
        staged.setUp()
        args, original = staged.cycle_args()
        with self.assertRaises(SystemExit) as duplicate, contextlib.redirect_stderr(io.StringIO()):
            staged.invoke_cycle([*args, "--https-port", "18444"])
        self.assertEqual(duplicate.exception.code, 2)
        changed_port = args.copy()
        changed_port[args.index("--https-port") + 1] = "18444"
        for changed in (
            args[:-2],
            args + ["--approval-seconds", "1"],
            changed_port,
            args[:-1] + [str(self.root / "wrong.json")],
        ):
            self.assertEqual(staged.invoke_cycle(changed)[0], 1)
        path = Path(args[-1])
        valid = json.loads(path.read_text())
        staged.write(path, valid | {"pendingPull": True})
        self.assertEqual(staged.invoke_cycle(args)[1]["failure"]["category"], "identity-mismatch")
        staged.write(path, valid)
        staged.write(minimal_argo.receipt_path(staged.target), original | {"phase": "suspended"})
        self.assertEqual(staged.invoke_cycle(args)[1]["failure"]["category"], "identity-mismatch")
        node = next(iter(valid["nodes"].values()))
        next(iter(node.values()))["repoDigest"] = "changed"
        staged.write(path, valid)
        self.assertEqual(staged.invoke_cycle(args)[0], 1)

    def test_refuses_a_short_window_before_reading_inputs_or_starting_children(self):
        code, result = self.cycle("--duration-seconds", "30", "--interval-seconds", "3")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "inadequate-window")
        self.assertEqual(list(self.root.iterdir()), [])


class ExecutedArgoCycleTests(unittest.TestCase):
    def interrupt_checkpoint(self, provider):
        sync = os.fsync
        injected = False

        def checkpoint_sync(descriptor):
            nonlocal injected
            if injected or not stat.S_ISREG(os.fstat(descriptor).st_mode):
                return sync(descriptor)
            path = Path(f"/proc/self/fd/{descriptor}")
            name = path.readlink().name
            if ".argo-cycle." in name and not name.endswith(".jsonl"):
                injected = True
                injected = provider.interrupt(json.loads(path.read_bytes()))
            return sync(descriptor)

        self.enterContext(patch.object(os, "fsync", side_effect=checkpoint_sync))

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
        # Supply a real descriptor for the CLI without borrowing the test runner's stdin.
        approval_input = self.enterContext(Path(os.devnull).open())
        self.enterContext(patch.object(sys, "stdin", approval_input))
        self.enterContext(patch.object(cycle, "approve", side_effect=provider.approve))
        preparation_check = self.enterContext(
            patch.object(adapter.resource_peaks, "preparation_account")
        )
        if mode == "preparation-full":
            preparation_check.side_effect = adapter.failure.Failure(
                {"category": "resource-bound-exceeded", "phase": "receipt-setup"}
            )
        if mode in {"checkpoint-interruption", "slow-checkpoint", "replaced-peak"}:
            self.interrupt_checkpoint(provider)
        code, preview = staged.invoke_cycle(args)
        self.assertEqual(code, 0)
        if mode in {"busy", "invalid-lock"}:
            lock = staged.target.directory / f"{staged.target.name}.argo-cycle.lock"
            stream = self.enterContext(lock.open("wb"))
            lock.chmod(0o600 if mode == "busy" else 0o644)
            fcntl.flock(stream, fcntl.LOCK_EX)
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
        if mode in {"busy", "invalid-lock"}:
            self.assertEqual(provider.commands, [])
            return code, result, {}, provider
        if mode == "preparation-full":
            self.assertEqual(preparation_check.call_count, 1)
            self.assertEqual(list(staged.target.directory.glob("*.argo-cycle.*")), [])
            self.assertEqual(provider.commands, [])
            return code, result, {}, provider
        journal = staged.target.directory / result["cycleReceipt"]
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        receipt = json.loads(journal.read_text(encoding="utf-8"))
        self.assertEqual(receipt["originalLifecycle"], original)
        self.assertTrue(provider.stopped, result)
        return code, result, receipt, provider

    def test_concurrent_cycle_cannot_start_a_collector(self):
        code, result, _, _ = self.run_cycle("busy")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "operation-in-progress")

    def test_nonprivate_target_lock_is_refused(self):
        self.assertEqual(self.run_cycle("invalid-lock")[0], 1)

    def test_never_reports_success_after_a_native_or_evidence_failure(self):
        for mode, category in (
            ("wrong-target", "native-operation-failed"),
            ("not-ready", "lifecycle-not-converged"),
            ("wrong-phase", "identity-mismatch"),
            ("bad-history", "identity-mismatch"),
            ("failed-exit", "native-operation-failed"),
            ("missing-proof", "incomplete-qualification"),
            ("wrong-proof", "identity-mismatch"),
            ("changed-after", "identity-mismatch"),
            ("lost-after", "identity-mismatch"),
            ("lost-before", "native-operation-failed"),
            ("no-samples", "timeout"),
        ):
            with self.subTest(mode=mode), contextlib.ExitStack() as stack:
                case = ExecutedArgoCycleTests()
                stack.callback(case.doCleanups)
                code, result, receipt, _ = case.run_cycle(mode)
                self.assertEqual(code, 1)
                self.assertEqual(result["status"], "incomplete")
                self.assertEqual(receipt["failure"]["category"], category)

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

    def test_refuses_to_write_cycle_files_without_preparation_headroom(self):
        code, result, _, _ = self.run_cycle("preparation-full")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "resource-bound-exceeded")

    def test_refuses_qualification_of_different_peak_bytes(self):
        code, result, _, provider = self.run_cycle("mismatched-qualification")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "identity-mismatch")
        self.assertEqual(provider.commands[-1], "qualify")

    def test_refuses_a_replaced_peak_path_even_with_identical_bytes(self):
        code, result, _, provider = self.run_cycle("replaced-peak")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "identity-mismatch")
        self.assertNotIn("qualify", provider.commands)

    def test_rejects_reordered_samples_and_early_exit_before_mutation(self):
        for mode, category in (("reordered", "incomplete-cycle"), ("early", "timeout")):
            with self.subTest(mode=mode), contextlib.ExitStack() as stack:
                case = ExecutedArgoCycleTests()
                stack.callback(case.doCleanups)
                code, result, receipt, provider = case.run_cycle(mode)
                self.assertEqual(code, 1)
                self.assertEqual(receipt["failure"]["category"], category)
                self.assertEqual(result["status"], "incomplete")
                self.assertEqual(provider.commands, ["collect"])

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

    def test_refuses_to_launch_when_the_checkpoint_consumes_the_window_margin(self):
        code, result, receipt, provider = self.run_cycle("slow-checkpoint")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "inadequate-window")
        self.assertEqual(receipt["latestLifecycle"]["phase"], "running")
        self.assertEqual(provider.commands, ["collect", "status"])

    def test_interrupted_checkpoint_still_records_cancellation_and_latest_phase(self):
        code, result, receipt, provider = self.run_cycle("checkpoint-interruption")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "cancelled")
        self.assertTrue(result["requiresLifecycleInspection"])
        self.assertEqual(receipt["originalLifecycle"]["phase"], "running")
        self.assertEqual(receipt["latestLifecycle"]["phase"], "suspended")
        self.assertEqual(provider.commands, ["collect", "status", "suspend"])
        self.assertEqual(list(provider.target.directory.glob("*.pending")), [])

    def test_interrupted_suspend_preserves_both_receipts_and_never_resumes(self):
        code, result, receipt, provider = self.run_cycle("interruption")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "timeout")
        self.assertEqual(receipt["pendingAction"], "suspend")
        self.assertTrue(result["requiresLifecycleInspection"])
        self.assertEqual(receipt["latestLifecycle"]["phase"], "suspending")
        self.assertEqual(receipt["originalLifecycle"]["history"], {"prior": "retained"})
        self.assertEqual(provider.commands, ["collect", "status", "suspend"])
