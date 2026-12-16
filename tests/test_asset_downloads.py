"""Exercise capability download boundaries with offline subprocess streams."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.capabilities.argo_workflows import cli as workflows
from scripts.capabilities.database import assets as database
from scripts.capabilities.delegated_argo import config as delegated_argo
from scripts.capabilities.network import assets as network
from src.k8s_infrastructure_provider import assets as asset_transport
from tests.fixtures import asset_http


class AssetDownloadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_legacy_asset_commands_refuse_changed_bytes_from_an_unrelated_directory(self):
        release = network.selection()
        selected = {
            "scripts.network": [release["cilium"], release["gateway"], *release["ciliumCRDs"]],
            "scripts.database": [
                asset
                for name, asset in database.selection()["assets"].items()
                if name != "kind-storage"
            ],
            "scripts.delegated_argo": delegated_argo.selection().values(),
            "scripts.workflows": [workflows.load_selection()],
        }
        for assets in selected.values():
            for asset in assets:
                asset_http.stage(self.root, dict(asset), b"invalid yaml: [")
        with asset_http.environment(self.root):
            for module in selected:
                with self.subTest(module=module):
                    result = subprocess.run(
                        [sys.executable, "-m", module, "asset-check"],
                        cwd=self.root,
                        capture_output=True,
                        timeout=15,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(b"Upstream asset SHA-256 mismatch", result.stdout)
                    self.assertEqual(result.stderr, b"")

    def test_worker_startup_output_cannot_change_verified_bytes(self):
        asset = {"url": "https://raw.githubusercontent.com/example/repo/v1/asset"}
        asset_http.stage(self.root, asset, b"abc")
        with asset_http.environment(self.root):
            with (self.root / "sitecustomize.py").open("a") as hook:
                hook.write("print('startup noise')\n")
            for limit, reason in (
                (3, asset_transport.Failure.SIZE),
                (64, asset_transport.Failure.DIGEST),
            ):
                with (
                    self.subTest(limit=limit),
                    self.assertRaises(asset_transport.DownloadError) as failed,
                ):
                    asset_transport.fetch_assets([(asset["url"], asset["sha256"])], limit=limit)
                self.assertIs(failed.exception.failure, reason)

    def test_slow_trickle_hits_the_per_transfer_wall_clock_deadline(self):
        asset = {"url": "https://raw.githubusercontent.com/example/repo/v1/slow"}
        asset_http.stage(self.root, asset, b"x" * 100)
        with (
            asset_http.environment(self.root, "slow"),
            self.assertRaisesRegex(asset_transport.DownloadError, "download timed out"),
        ):
            asset_transport.fetch_assets(
                [(asset["url"], asset["sha256"])], limit=128, transfer_timeout=1
            )
        self.assertEqual(len(list(self.root.glob("started-*"))), 1)

    def test_shared_deadline_caps_concurrency_and_prevents_later_requests(self):
        asset = {"url": "https://raw.githubusercontent.com/example/repo/v1/block"}
        asset_http.stage(self.root, asset, b"abc")
        with (
            asset_http.environment(self.root, "blocked"),
            self.assertRaisesRegex(asset_transport.DownloadError, "download timed out"),
        ):
            asset_transport.fetch_assets(
                [(asset["url"], asset["sha256"])] * 8, limit=3, operation_timeout=2
            )
        self.assertEqual(len(list(self.root.glob("started-*"))), 4)

    def test_delegated_argo_preserves_inventory_and_parses_only_verified_bytes(self):
        selected = delegated_argo.selection()
        staged = {}
        for name, asset in selected.items():
            staged[name] = asset_http.stage(
                self.root, asset, json.dumps({"kind": "ConfigMap", "name": name}).encode()
            )
        path = self.root / "releases.json"
        path.write_text(json.dumps(selected), encoding="utf-8")
        with asset_http.environment(self.root), patch.object(delegated_argo, "SELECTION", path):
            self.assertEqual(
                delegated_argo.download_assets(),
                {name: [{"kind": "ConfigMap", "name": name}] for name in selected},
            )
            staged["argocd"].write_bytes(b"invalid yaml: [")
            with self.assertRaisesRegex(asset_transport.DownloadError, "SHA-256 mismatch"):
                delegated_argo.download_assets()

    def test_workflows_preserves_topology_checks_after_byte_verification(self):
        selected = workflows.load_selection()
        resources = asset_http.workflow_resources(selected["version"], workflows.CRDS)
        data = "\n---\n".join(map(json.dumps, resources)).encode()
        staged = asset_http.stage(self.root, selected, data)
        with asset_http.environment(self.root):
            self.assertEqual(workflows.download_manifest(selected), data)
            staged.write_bytes(b"invalid yaml: [")
            with self.assertRaisesRegex(asset_transport.DownloadError, "SHA-256 mismatch"):
                workflows.download_manifest(selected)
            asset_http.stage(self.root, selected, b'{"kind": "ConfigMap"}')
            with self.assertRaisesRegex(ValueError, "resource inventory changed"):
                workflows.download_manifest(selected)
