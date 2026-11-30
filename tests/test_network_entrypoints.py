"""Exercise the original network command and bounded worker offline."""

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from scripts.capabilities.network import assets as network_assets

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT / "clusters/local-kind/isolated-network-local/releases.json"


class NetworkCommandTests(unittest.TestCase):
    def test_original_command_previews_release_selection_and_dispatches_qualification(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command = [
                sys.executable,
                "-m",
                "scripts.network",
                "qualify",
                "--profile",
                "isolated-network-local",
                "--consumer",
                "neutral",
                "--docker-context",
                "local-engine",
                "--state-root",
                directory,
                "--https-port",
                "18443",
            ]
            env = {
                **os.environ,
                "PATH": str(root / "no-provider-tools"),
                "PYTHONPATH": str(ROOT),
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            preview = subprocess.run(
                command, cwd=root, env=env, capture_output=True, timeout=10, check=True
            )
            result = json.loads(preview.stdout)
            self.assertEqual(preview.stderr, b"")
            self.assertEqual(result["execution"], "not-performed")
            self.assertEqual(result["origin"], "https://neutral.localhost:18443")
            self.assertEqual(result["assets"], json.loads(RELEASES.read_bytes()))
            self.assertEqual(list(root.iterdir()), [])

            owner = root / ".local" / "neutral-local.owner.json"
            owner.parent.mkdir(mode=0o700)
            owner.write_bytes(b"{}")
            refused = subprocess.run(
                [*command, "--execute"],
                cwd=root,
                env=env,
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(refused.returncode, 1)
            self.assertEqual(refused.stderr, b"")
            self.assertEqual(
                refused.stdout,
                b"Networking refused or incomplete: Consumer ownership/profile/context mismatch\n",
            )
            self.assertEqual(list(owner.parent.iterdir()), [owner])
            self.assertEqual(owner.read_bytes(), b"{}")


class NetworkWorkerTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.fixture = Path(fixture.name)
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
    root = Path(os.environ["NETWORK_ASSET_FIXTURE"])
    if os.environ["NETWORK_ASSET_FIXTURE_BLOCK"] == "1":
        (root / "read-started").touch()
        time.sleep(60)
    return (root / hashlib.sha256(url.encode()).hexdigest()).open("rb")

urllib.request.urlopen = fixture_urlopen
""",
            encoding="utf-8",
        )

    def stage(self, asset: dict, content: bytes) -> Path:
        asset["sha256"] = hashlib.sha256(content).hexdigest()
        path = self.fixture / hashlib.sha256(asset["url"].encode()).hexdigest()
        path.write_bytes(content)
        return path

    def run_worker(
        self,
        pins: bytes,
        timeout: int,
        check_worker: Callable[[], None],
        *,
        block: bool = False,
    ) -> None:
        run = subprocess.run
        worker_dirs: list[Path] = []

        bound = timeout

        def observe(
            command: list[str], *, input: bytes, capture_output: bool, timeout: int, check: bool
        ) -> subprocess.CompletedProcess[bytes]:
            worker = Path(command[3])
            self.assertEqual(command, [sys.executable, "-m", "scripts.network_assets", str(worker)])
            worker_dirs.append(worker)
            self.assertEqual(stat.S_IMODE(worker.stat().st_mode), 0o700)
            self.assertEqual(input, pins)
            self.assertTrue(capture_output)
            self.assertTrue(check)
            self.assertEqual(timeout, bound)
            env = {
                **os.environ,
                "PATH": str(self.fixture / "no-provider-tools"),
                "PYTHONPATH": os.pathsep.join((str(self.fixture), str(ROOT))),
                "PYTHONDONTWRITEBYTECODE": "1",
                "NETWORK_ASSET_FIXTURE": str(self.fixture),
                "NETWORK_ASSET_FIXTURE_BLOCK": str(int(block)),
            }
            result = run(
                command,
                cwd=ROOT,
                env=env,
                input=input,
                capture_output=True,
                timeout=timeout,
                check=check,
            )
            self.assertEqual(result.stderr, b"")
            self.assertEqual({path.name for path in worker.iterdir()}, {"chart.tgz", "crds.json"})
            return result

        with patch.object(subprocess, "run", side_effect=observe):
            check_worker()
        self.assertEqual(len(worker_dirs), 1)
        self.assertFalse(worker_dirs[0].exists())

    def test_original_worker_reads_supplied_bytes_and_returns_private_files(self):
        selection = json.loads(RELEASES.read_bytes())
        chart = b"fixture chart bytes\x00\xff"
        chart_file = self.stage(selection["cilium"], chart)
        gateway = [
            {"kind": "CustomResourceDefinition", "metadata": {"name": name}}
            for name in sorted(network_assets.GATEWAY_CRDS)
        ]
        self.stage(selection["gateway"], "\n---\n".join(map(json.dumps, gateway)).encode())
        cilium = []
        for index, asset in enumerate(selection["ciliumCRDs"]):
            resource = {
                "kind": "CustomResourceDefinition",
                "metadata": {"name": f"fixture-{index}.cilium.io"},
            }
            cilium.append(resource)
            self.stage(asset, json.dumps(resource).encode())
        pins = b"\n" + json.dumps(selection, indent=2).encode() + b"\n\t"

        def check_output() -> None:
            self.assertEqual(
                network_assets.download_bounded(pins, timeout=10), (chart, gateway + cilium)
            )

        self.run_worker(pins, 10, check_output)

        chart_file.write_bytes(b"changed asset")

        def check_failure() -> None:
            with self.assertRaises(subprocess.CalledProcessError) as failed:
                network_assets.download_bounded(pins, timeout=10)
            self.assertIn(b"Networking asset size or SHA-256 mismatch", failed.exception.stderr)

        self.run_worker(pins, 10, check_failure)

    def test_original_worker_is_terminated_during_a_blocked_read(self):
        pins = RELEASES.read_bytes()

        def check_timeout() -> None:
            with self.assertRaises(subprocess.TimeoutExpired) as failed:
                network_assets.download_bounded(pins, timeout=2)
            self.assertEqual(failed.exception.timeout, 2)
            self.assertTrue((self.fixture / "read-started").is_file())

        self.run_worker(pins, 2, check_timeout, block=True)
