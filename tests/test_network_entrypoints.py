"""Exercise the original network command and bounded worker offline."""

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
from src.k8s_infrastructure_provider import asset_manifests
from tests.fixtures import asset_http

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

    def run_worker(
        self,
        pins: bytes,
        timeout: int,
        check_worker: Callable[[], None],
        *,
        block: bool = False,
    ) -> None:
        run = asset_manifests.run_asset_worker
        worker_dirs: list[Path] = []
        bound = timeout

        def observe(command: list[str], data: bytes, *, timeout: int, **kwargs) -> bytes:
            worker = Path(command[3])
            self.assertEqual(command, [sys.executable, "-m", "scripts.network_assets", str(worker)])
            worker_dirs.append(worker)
            self.assertEqual(stat.S_IMODE(worker.stat().st_mode), 0o700)
            self.assertEqual(data, pins)
            self.assertEqual(timeout, bound)
            result = run(command, data, timeout=timeout, **kwargs)
            self.assertEqual({path.name for path in worker.iterdir()}, {"chart.tgz", "crds.json"})
            return result

        with (
            asset_http.environment(self.fixture, "blocked" if block else ""),
            patch.object(asset_manifests, "run_asset_worker", side_effect=observe),
        ):
            check_worker()
        self.assertEqual(len(worker_dirs), 1)
        self.assertFalse(worker_dirs[0].exists())

    def test_original_worker_reads_supplied_bytes_and_returns_private_files(self):
        selection = json.loads(RELEASES.read_bytes())
        chart = b"fixture chart bytes\x00\xff"
        chart_file = asset_http.stage(self.fixture, selection["cilium"], chart)
        gateway = [
            {"kind": "CustomResourceDefinition", "metadata": {"name": name}}
            for name in sorted(network_assets.GATEWAY_CRDS)
        ]
        asset_http.stage(
            self.fixture, selection["gateway"], "\n---\n".join(map(json.dumps, gateway)).encode()
        )
        cilium = []
        for index, asset in enumerate(selection["ciliumCRDs"]):
            resource = {
                "kind": "CustomResourceDefinition",
                "metadata": {"name": f"fixture-{index}.cilium.io"},
            }
            cilium.append(resource)
            asset_http.stage(self.fixture, asset, json.dumps(resource).encode())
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
            self.assertEqual(failed.exception.stderr, b"Upstream asset SHA-256 mismatch\n")

        self.run_worker(pins, 10, check_failure)

    def test_original_worker_is_terminated_during_a_blocked_read(self):
        pins = RELEASES.read_bytes()

        def check_timeout() -> None:
            with self.assertRaises(subprocess.TimeoutExpired) as failed:
                network_assets.download_bounded(pins, timeout=2)
            self.assertEqual(failed.exception.timeout, 2)
            self.assertTrue(any(self.fixture.glob("started-*")))

        self.run_worker(pins, 2, check_timeout, block=True)
