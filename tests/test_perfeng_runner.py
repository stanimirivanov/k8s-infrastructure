"""Check the pinned runner's process boundary without launching host tools."""

import os
import subprocess
import unittest
from threading import Event
from unittest.mock import patch

from scripts import local_kind
from src.k8s_infrastructure_provider import runtime


class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.launch = self.enterContext(patch.object(subprocess, "Popen"))
        self.process = self.launch.return_value.__enter__.return_value
        self.process.stdin = None
        self.process.stdout = self.pipe(b"")
        self.process.stderr = self.pipe(b"")
        self.process.returncode = 0

    def pipe(self, data: bytes):
        reader, writer = os.pipe()
        with os.fdopen(writer, "wb") as stream:
            stream.write(data)
        return self.enterContext(os.fdopen(reader, "rb"))

    def test_explicit_context_and_isolated_commands_drop_ambient_selection(self) -> None:
        ambient = {
            "PATH": "/tools",
            "DOCKER_HOST": "tcp://remote",
            "DOCKER_CONTEXT": "other",
            "DOCKER_CERT_PATH": "/private",
            "DOCKER_TLS_VERIFY": "1",
            "KUBECONFIG": "/private",
            "HELM_KUBETOKEN": "private",
            "KUBERNETES_MASTER": "remote",
            "KIND_EXPERIMENTAL_SNAPSHOTTER": "other",
        }
        with patch.dict(os.environ, ambient, clear=True):
            local_kind.run(["kind"], docker_context="selected")
            self.assertEqual(
                self.launch.call_args.kwargs["env"],
                {
                    "PATH": "/tools",
                    "DOCKER_CONTEXT": "selected",
                    "KIND_EXPERIMENTAL_PROVIDER": "docker",
                },
            )
            local_kind.run(["kind"], isolated_environment={"HOME": "/isolated"})
            self.assertEqual(
                self.launch.call_args.kwargs["env"],
                {
                    "HOME": "/isolated",
                    "KIND_EXPERIMENTAL_PROVIDER": "docker",
                },
            )

    def test_invalid_deadline_and_pre_cancelled_call_never_start(self) -> None:
        with self.assertRaisesRegex(ValueError, "positive"):
            local_kind.run(["kind"], timeout=0)
        stop = Event()
        stop.set()
        with self.assertRaises(KeyboardInterrupt):
            local_kind.run(["kind"], cancelled=stop)
        self.launch.assert_not_called()

    def test_watchdog_inherits_lock_and_reports_timeout(self) -> None:
        for status in (124, 137, -9):
            self.process.returncode = status
            with self.assertRaises(runtime.CommandFailure) as caught:
                local_kind.run(["kind"], timeout=7, cancelled=Event(), hold_lock=42)
            self.assertTrue(caught.exception.timed_out)
            with self.assertRaises(runtime.CommandFailure) as ordinary:
                local_kind.run(["kind"], timeout=7)
            self.assertEqual(ordinary.exception.exit_code, status)
        self.assertEqual(self.launch.call_args.kwargs["stdin"], None)
        with self.assertRaises(runtime.CommandFailure):
            local_kind.run(["kind"], timeout=7, cancelled=Event(), hold_lock=42)
        self.assertEqual(
            self.launch.call_args.args[0], ["timeout", "--kill-after=2s", "7s", "kind"]
        )
        self.assertEqual(self.launch.call_args.kwargs["pass_fds"], (42,))
        self.assertTrue(self.launch.call_args.kwargs["start_new_session"])

    def test_cancel_during_wait_terminates_the_owned_session(self) -> None:
        stop = Event()

        def cancel(**kwargs: object) -> None:
            self.assertEqual(kwargs["timeout"], 1)
            stop.set()
            raise subprocess.TimeoutExpired("kind", 1)

        self.process.wait.side_effect = cancel
        with patch.object(runtime, "terminate") as terminate, self.assertRaises(KeyboardInterrupt):
            local_kind.run(["kind"], cancelled=stop)
        terminate.assert_called_once_with(self.process)
        self.process.wait.assert_called_once()

    def test_kubectl_failure_exposes_only_classified_denial(self) -> None:
        self.process.returncode = 1
        for stderr, expected in (
            (b"private: exceeded quota: capacity, details", ("quota", "capacity")),
            (b"Error from server (Forbidden) private cannot read", ("authorization", "forbidden")),
            (b"unclassified private error", None),
            (
                b"ValidatingAdmissionPolicy 'policy' with binding 'binding' denied request: private",
                ("admission", "policy"),
            ),
            (
                b"ValidatingAdmissionPolicy 'policy' with binding 'binding' denied request: failed to configure binding: no params found for policy binding with `Deny` parameterNotFoundAction",
                ("admission-parameter-pending", "policy"),
            ),
        ):
            self.process.stdout = self.pipe(b"private")
            self.process.stderr = self.pipe(stderr)
            with (
                self.subTest(expected=expected),
                self.assertRaises(runtime.CommandFailure) as caught,
            ):
                local_kind.run(["kubectl", "private"])
            self.assertEqual(caught.exception.denial, expected)
            self.assertNotIn("private", str(caught.exception))
