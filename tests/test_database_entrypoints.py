"""Exercise the legacy bounded database worker with offline asset bytes."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.capabilities.database import assets as database_assets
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
        expected = {
            name: [{"kind": "ConfigMap", "metadata": {"name": name}}]
            for name in self.selection["assets"]
        }
        asset_files = {}
        for name, documents in expected.items():
            content = json.dumps(documents[0]).encode()
            if name == "kind-storage":
                images = self.selection["images"]
                provisioner = images["kind-provisioner"].split("@")[0]
                helper = images["kind-helper"].split("@")[0]
                prefix = f"{provisioner}\n{helper}\nconst defaultStorageManifest = `\n"
                content = prefix.encode() + content + b"\n`\n"
            asset_files[name] = asset_http.stage(
                self.fixture, self.selection["assets"][name], content
            )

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

    def test_caller_times_out_during_the_original_worker_asset_read(self):
        os.environ["ASSET_HTTP_MODE"] = "blocked"
        request = json.dumps(self.selection).encode()

        with self.assertRaises(subprocess.TimeoutExpired) as failed:
            database_assets.download_bounded(request, timeout=2)

        self.assertEqual(failed.exception.cmd, [sys.executable, "-m", "scripts.database_assets"])
        self.assertEqual(failed.exception.timeout, 2)
        self.assertTrue(any(self.fixture.glob("started-*")))
