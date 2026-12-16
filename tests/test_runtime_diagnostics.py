"""Verify provider failure evidence and launcher exception compatibility."""

import subprocess
import unittest

from scripts import bootstrap_failure, local_kind
from scripts.providers.local_kind import runtime
from scripts.runtime import diagnostics
from src.k8s_infrastructure_provider.asset_transport import AssetWorkerError, DownloadError
from src.k8s_infrastructure_provider.asset_transport import Failure as AssetFailure


class RuntimeDiagnosticsTests(unittest.TestCase):
    def test_legacy_and_canonical_diagnostics_share_the_launcher_exception(self):
        self.assertIs(bootstrap_failure, diagnostics)
        self.assertIs(runtime.CommandFailure, local_kind.CommandFailure)
        self.assertIs(diagnostics.CommandFailure, local_kind.CommandFailure)
        error = local_kind.CommandFailure(
            "private diagnostic", exit_code=23, denial=("admission", "example-policy")
        )
        self.assertIsInstance(error, ValueError)
        self.assertEqual(
            (error.exit_code, error.timed_out, error.denial),
            (
                23,
                False,
                ("admission", "example-policy"),
            ),
        )
        self.assertEqual(
            diagnostics.evidence(error, "sampling"),
            {"category": "dependency-failure", "phase": "sampling", "exitCode": 23},
        )

    def test_asset_phase_preserves_only_allowlisted_reasons(self):
        for reason in AssetFailure:
            for error in (
                DownloadError(reason),
                AssetWorkerError(1, ["private-command"], stderr=f"{reason.value}\n".encode()),
            ):
                with (
                    self.subTest(reason=reason, error=type(error)),
                    self.assertRaises(diagnostics.Failure) as raised,
                ):
                    with diagnostics.phase("network-assets", "dependency-failure"):
                        raise error
                fields = raised.exception.evidence
                self.assertEqual(fields["assetFailure"], reason.name.lower())
                self.assertEqual(
                    fields["category"],
                    "timeout" if reason is AssetFailure.TIMEOUT else "dependency-failure",
                )
                self.assertNotIn("private", str(fields))
        unknown = AssetWorkerError(17, ["private-command"], stderr=b"private-error")
        self.assertEqual(
            diagnostics.evidence(unknown, "storage"),
            {
                "category": "dependency-failure",
                "phase": "storage",
                "exitCode": 17,
            },
        )

    def test_phase_emits_only_safe_failure_fields(self):
        command = ["kubectl", "private-argument"]
        output = b"private-output" * 1024
        cases = (
            (
                local_kind.CommandFailure("private-timeout-detail", timed_out=True),
                {"category": "timeout", "timedOut": True},
            ),
            (
                subprocess.TimeoutExpired(command, 1, output=output, stderr=b"private-error"),
                {"category": "timeout", "timedOut": True},
            ),
            (
                subprocess.CalledProcessError(7, command, output=output, stderr=b"private-error"),
                {"category": "dependency-failure", "exitCode": 7},
            ),
            (KeyboardInterrupt("private-cancellation-detail"), {"category": "cancelled"}),
        )
        for error, expected in cases:
            with self.subTest(category=expected["category"]):
                with self.assertRaises(diagnostics.Failure) as caught:
                    with diagnostics.phase("sampling", "internal-defect"):
                        raise error
                self.assertEqual(caught.exception.evidence, {"phase": "sampling", **expected})
                self.assertEqual(str(caught.exception), f"{expected['category']}: sampling")
