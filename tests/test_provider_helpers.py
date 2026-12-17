"""Exercise the provider contracts without an installed cluster or credentials."""

import json
import os
import select
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from scripts import bootstrap_failure, local_kind, process_tree
from scripts.kube import quantities
from src.k8s_infrastructure_provider import Kubectl, quantity, runtime

METADATA = {"name": "a", "namespace": "demo"}
ITEM = {"apiVersion": "batch/v1", "kind": "Job", "metadata": METADATA}
CREATED = ITEM | {"metadata": {**METADATA, "uid": "abc"}}


class ProviderHelpers(unittest.TestCase):
    def test_checkout_identity(self):
        self.assertIs(quantity, quantities.quantity)
        self.assertIs(runtime.terminate, process_tree.terminate)
        self.assertIs(runtime.CommandFailure, local_kind.CommandFailure)
        self.assertIs(runtime.IdentityMismatch, bootstrap_failure.IdentityMismatch)
        self.assertIs(runtime.Failure, bootstrap_failure.Failure)
        self.assertIs(runtime.evidence, bootstrap_failure.evidence)

    def test_target_identity_and_stdin(self):
        runner = Mock()
        client = Kubectl(Path("/private/config"), "kind-fixture", runner)
        for response in (CREATED, {"items": [CREATED]}):
            runner.return_value = json.dumps(response)
            self.assertEqual(client.create_identified(ITEM, manager="test"), CREATED)
        runner.assert_called_with(
            [
                "kubectl",
                "--kubeconfig",
                "/private/config",
                "--context",
                "kind-fixture",
                "--request-timeout=30s",
                "create",
                "--field-manager=test",
                "-f",
                "-",
                "-o",
                "json",
            ],
            input_data=json.dumps({"apiVersion": "v1", "kind": "List", "items": [ITEM]}).encode(),
        )
        runner.reset_mock()
        with self.assertRaisesRegex(ValueError, "documents or raw input"):
            client.run(["apply"], [ITEM], input_data=b"private")
        runner.assert_not_called()
        client.run(["apply"], input_data=b"raw")
        self.assertEqual(runner.call_args.kwargs["input_data"], b"raw")

    def test_create_refuses_malformed_or_replaced_identity(self):
        runner = Mock()
        client = Kubectl(Path("config"), "kind-fixture", runner)
        for response in (
            "private{",
            "null",
            '{"items":[]}',
            json.dumps(ITEM),
            *(
                json.dumps(CREATED | change)
                for change in (
                    {"kind": "Deployment"},
                    {"apiVersion": "v2"},
                    {"metadata": {"name": "a", "uid": "abc"}},
                    {"metadata": {"name": "b", "uid": "abc", "namespace": "demo"}},
                )
            ),
        ):
            runner.return_value = response
            with self.subTest(response=response), self.assertRaises(ValueError) as caught:
                client.create_identified(ITEM)
            self.assertNotIn("private", str(caught.exception))

    def test_partial_output_and_limit(self):
        with TemporaryDirectory() as directory:

            def read(code: str, limit: int = 4) -> bytes:
                return runtime.checked_output(
                    [sys.executable, "-c", code], Path(directory), env={}, timeout=2, limit=limit
                )

            for size in (0, 3, 4):
                self.assertEqual(read(f"import os; os.write(1,b'x'*{size})"), b"x" * size)
            with self.assertRaisesRegex(ValueError, "exceeded its limit"):
                read("print('xxxx')")
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                read("import sys; print('abc'); sys.exit('private')")
            self.assertIsNone(failure.exception.output)
            self.assertIsNone(failure.exception.stderr)
            self.assertEqual(
                runtime.evidence(failure.exception, "read"),
                {"category": "dependency-failure", "phase": "read", "exitCode": 1},
            )

    def test_refuse_invalid_bounds_before_launch(self):
        with patch("subprocess.Popen", side_effect=AssertionError):
            with self.assertRaises(subprocess.TimeoutExpired):
                runtime.checked_output(["tool"], Path.cwd(), env={}, timeout=0, limit=1)
            with self.assertRaises(ValueError):
                runtime.checked_output(["tool"], Path.cwd(), env={}, timeout=1, limit=-1)

    def test_timeout_and_interruption_stop_descendants_after_partial_output(self):
        child = """
import os, signal, sys, time
from pathlib import Path
pid = os.fork()
if pid:
    Path("child").write_text(str(pid))
    os.write(1, b"private")
    if sys.argv[1] == "interrupt":
        os.kill(os.getppid(), signal.SIGUSR1)
time.sleep(20)
"""

        def cancel(signum, frame):
            raise KeyboardInterrupt

        previous = signal.signal(signal.SIGUSR1, cancel)
        self.addCleanup(signal.signal, signal.SIGUSR1, previous)
        for action, expected in (
            ("interrupt", KeyboardInterrupt),
            ("wait", subprocess.TimeoutExpired),
        ):
            with self.subTest(action=action), TemporaryDirectory() as directory:
                with self.assertRaises(expected) as caught:
                    runtime.checked_output(
                        [sys.executable, "-c", child, action],
                        Path(directory),
                        env={},
                        timeout=2,
                        limit=10,
                    )
                self.assertNotIn("private", str(runtime.evidence(caught.exception, "read")))
                pid = int((Path(directory) / "child").read_text())
                try:
                    descriptor = os.pidfd_open(pid)
                except ProcessLookupError:
                    continue
                try:
                    self.assertTrue(select.select([descriptor], [], [], 1)[0])
                finally:
                    os.close(descriptor)
