"""Exercise the legacy bounded database worker with offline asset bytes."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.capabilities.database import assets as database_assets
from scripts.runtime import diagnostics
from src.k8s_infrastructure_provider.assets import DownloadError, Failure
from tests.fixtures import asset_http


class DatabaseWorkerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fixture = Path(temporary.name)
        environment = asset_http.environment(self.fixture)
        environment.start()
        self.addCleanup(environment.stop)
        self.selection = database_assets.selection()

    def test_original_worker_uses_stdin_and_emits_only_asset_json(self):
        asset_files, expected = asset_http.stage_database(self.fixture, self.selection)
        request = b"\n" + json.dumps(self.selection, indent=2).encode() + b"\n\t"
        command = [sys.executable, "-m", "scripts.database_assets"]
        result = subprocess.run(
            command, cwd=self.fixture, input=request, capture_output=True, timeout=10, check=True
        )
        self.assertEqual(result.stdout, json.dumps(expected).encode() + b"\n")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(database_assets.download_bounded(request, timeout=10), expected)

        asset_files["cnpg"].write_bytes(b"changed asset")
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            database_assets.download_bounded(request, timeout=10)
        self.assertEqual(failed.exception.returncode, 1)
        self.assertEqual(failed.exception.cmd, command)
        self.assertEqual(failed.exception.stdout, b"")
        self.assertEqual(failed.exception.stderr, b"Upstream asset SHA-256 mismatch\n")
        self.assertEqual(str(failed.exception), "Upstream asset SHA-256 mismatch")

    def test_reported_timeout_survives_supervision(self):
        os.environ["ASSET_HTTP_MODE"] = "timeout"
        request = json.dumps(self.selection).encode()
        result = subprocess.run(
            [sys.executable, "-m", "scripts.database_assets"],
            cwd=self.fixture,
            input=request,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr),
            (1, b"", b"Upstream asset download timed out\n"),
        )
        with self.assertRaises(TimeoutError) as failed:
            database_assets.download_bounded(request, timeout=10)
        self.assertEqual(
            diagnostics.evidence(failed.exception, "assets"),
            diagnostics.evidence(DownloadError(Failure.TIMEOUT), "assets"),
        )

    def test_noisy_report_remains_generic(self):
        os.environ["ASSET_HTTP_MODE"] = "timeout"
        with (self.fixture / "sitecustomize.py").open("a") as hook:
            hook.write("import sys\nprint('https://private.invalid', file=sys.stderr)\n")
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            database_assets.download_bounded(json.dumps(self.selection).encode(), timeout=10)
        self.assertIn(b"private.invalid", failed.exception.stderr)
        self.assertEqual(str(failed.exception), "Upstream asset worker failed")
        self.assertEqual(
            diagnostics.evidence(failed.exception, "assets"),
            {"category": "dependency-failure", "phase": "assets", "exitCode": 1},
        )

    def test_missing_http_fixture_stops_before_the_worker_runs(self):
        # Shadow any installed tests package as well as the checkout.
        (self.fixture / "tests.py").touch()
        result = subprocess.run(
            [sys.executable, "-c", "print('worker started')"],
            cwd=self.fixture,
            env={**os.environ, "PYTHONPATH": str(self.fixture)},
            capture_output=True,
            timeout=10,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"offline HTTP fixture", result.stderr)

    def test_caller_times_out_during_the_original_worker_asset_read(self):
        os.environ["ASSET_HTTP_MODE"] = "blocked"
        request = json.dumps(self.selection).encode()

        with self.assertRaises(subprocess.TimeoutExpired) as failed:
            database_assets.download_bounded(request, timeout=2)

        self.assertEqual(failed.exception.cmd, [sys.executable, "-m", "scripts.database_assets"])
        self.assertEqual(failed.exception.timeout, 2)
        self.assertTrue(any(self.fixture.glob("started-*")))
        self.assertEqual(
            diagnostics.evidence(failed.exception, "assets")["assetFailure"], "timeout"
        )
