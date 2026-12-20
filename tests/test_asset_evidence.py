"""Check the real asset supervisor, CLI and saved failure receipt offline."""

import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.capabilities.network import cli
from scripts.providers.local_kind.minimal_demo import network
from scripts.runtime import diagnostics
from src.k8s_infrastructure_provider import assets
from src.k8s_infrastructure_provider.assets import _workers


class AssetEvidenceTests(unittest.TestCase):
    def test_staged_admission_distinguishes_size_digest_document_and_inventory(self):
        data = b"private: ["
        pin = {"sha256": hashlib.sha256(data).hexdigest()}
        for operation, content, expected in (
            (assets.parse_delegated_asset, b"x" * (assets.compat.MANIFEST_MAX_BYTES + 1), "size"),
            (assets.parse_database_asset, b"different", "digest"),
            (assets.parse_delegated_asset, data, "document"),
            (assets.parse_database_asset, data, "database_document"),
            (assets.validate_manifest, data, "document"),
            (assets.validate_manifest, b"kind: Deployment", "inventory"),
        ):
            with self.subTest(expected=expected), self.assertRaises(assets.DownloadError) as failed:
                selected = (
                    {"sha256": hashlib.sha256(content).hexdigest()}
                    if expected == "inventory"
                    else pin
                )
                operation(content, selected)
            self.assertEqual(
                diagnostics.evidence(failed.exception, "assets")["assetFailure"], expected
            )
            self.assertNotIn("private", str(failed.exception))

    def test_supervised_reasons_reach_cli_and_private_receipt(self):
        for report, fields in (
            (
                "asset-v1:timeout",
                {"category": "timeout", "timedOut": True, "assetFailure": "timeout"},
            ),
            (
                "asset-v1:signature",
                {"category": "dependency-failure", "exitCode": 1, "assetFailure": "signature"},
            ),
            (
                "asset-v1:timeout\nhttps://private.invalid",
                {"category": "dependency-failure", "exitCode": 1},
            ),
        ):
            with self.subTest(report=report), tempfile.TemporaryDirectory() as directory:
                self.check_receipt(Path(directory), report, fields)

    def check_receipt(self, root, report, fields):
        request = root / "request.json"
        request.write_text("{}")
        target = network.Target(
            "qual-neutral", "local-engine", root, network.MINIMAL_PROFILE, 18443
        )
        target.directory.mkdir(mode=0o700)
        receipt = target.directory / f"{target.name}.network-qualification.json"
        prior = dict.fromkeys(
            ("artifactDigest", "sourceProvenance", "nodeImage", "toolVersions", "networkAdmission"),
            {},
        )

        def fail_assets(*args):
            with diagnostics.phase("network-assets", "missing-prerequisite"):
                _workers.run_asset_worker(
                    [
                        sys.executable,
                        "-c",
                        "import sys; print('private output'); sys.exit(sys.argv[1])",
                        report,
                        "private argument",
                    ],
                    b"private payload",
                    root=root,
                    timeout=5,
                    terminate=lambda process: process.kill(),
                )

        output = io.StringIO()
        with (
            patch.object(network.provider.bootstrap, "network_operation"),
            patch.object(network.provider.bootstrap, "network_bootstrap", return_value=(prior, [])),
            patch.object(
                network.provider.network.lifecycle.runtime, "incarnation", return_value="offline"
            ),
            patch.object(network.host_observation, "mem_available", return_value=0),
            patch.object(network.operations, "run_qualification", side_effect=fail_assets),
            redirect_stdout(output),
        ):
            code = cli.main(
                [
                    "qualify",
                    "--profile",
                    network.MINIMAL_PROFILE,
                    "--consumer",
                    "qual-neutral",
                    "--docker-context",
                    "local-engine",
                    "--state-root",
                    str(root),
                    "--https-port",
                    "18443",
                    "--request",
                    str(request),
                    "--host-id",
                    "offline",
                    "--execute",
                ]
            )
        self.assertEqual(code, 1)
        expected = {"phase": "network-assets", **fields}
        self.assertEqual(json.loads(output.getvalue())["failure"], expected)
        self.assertEqual(json.loads(receipt.read_text())["failure"], expected)
        self.assertNotIn("private", receipt.read_text())
        for detail in ("private.invalid", "private argument", "private output", "private payload"):
            self.assertNotIn(detail, output.getvalue())
