"""Exercise the legacy bounded database worker with offline asset bytes."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.capabilities.database import assets as database_assets

ROOT = Path(__file__).resolve().parents[1]


class DatabaseWorkerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fixture = Path(temporary.name)
        (self.fixture / "sitecustomize.py").write_text(
            """\
import hashlib
import os
import time
import urllib.request
from pathlib import Path

def fixture_urlopen(url, *, timeout):
    if timeout != 30:
        raise ValueError("Unexpected asset request timeout")
    root = Path(os.environ["DATABASE_ASSET_FIXTURE"])
    if os.environ["DATABASE_ASSET_FIXTURE_BLOCK"] == "1":
        (root / "read-started").touch()
        time.sleep(60)
    return (root / hashlib.sha256(url.encode()).hexdigest()).open("rb")

urllib.request.urlopen = fixture_urlopen
""",
            encoding="utf-8",
        )
        environment = patch.dict(
            os.environ,
            {
                "PATH": str(self.fixture / "no-provider-tools"),
                "PYTHONPATH": os.pathsep.join((str(self.fixture), str(ROOT))),
                "PYTHONDONTWRITEBYTECODE": "1",
                "DATABASE_ASSET_FIXTURE": str(self.fixture),
                "DATABASE_ASSET_FIXTURE_BLOCK": "0",
            },
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.selection = database_assets.selection()

    def stage(self, name: str, content: bytes) -> Path:
        asset = self.selection["assets"][name]
        asset["sha256"] = hashlib.sha256(content).hexdigest()
        path = self.fixture / hashlib.sha256(asset["url"].encode()).hexdigest()
        path.write_bytes(content)
        return path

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
            asset_files[name] = self.stage(name, content)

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
        self.assertEqual(
            failed.exception.stderr.splitlines()[-1],
            b"ValueError: Database asset size or SHA-256 mismatch",
        )

    def test_caller_times_out_during_the_original_worker_asset_read(self):
        os.environ["DATABASE_ASSET_FIXTURE_BLOCK"] = "1"
        request = json.dumps(self.selection).encode()

        with self.assertRaises(subprocess.TimeoutExpired) as failed:
            database_assets.download_bounded(request, timeout=2)

        self.assertEqual(failed.exception.cmd, [sys.executable, "-m", "scripts.database_assets"])
        self.assertEqual(failed.exception.timeout, 2)
        self.assertTrue((self.fixture / "read-started").is_file())
