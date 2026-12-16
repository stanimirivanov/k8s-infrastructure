"""Verify release framing at the original asset worker boundaries."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.capabilities.database import assets as database
from scripts.capabilities.network import assets as network
from src.k8s_infrastructure_provider import assets
from tests.fixtures import asset_http

LIMIT = 65536
OVERSIZE = "Asset release declaration exceeds its byte limit"


class AssetWorkerInputTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "output"
        self.output.mkdir()

    def test_selectors_receive_complete_bytes_or_nothing(self):
        for module in (database, network):
            original = module.RELEASE_FILE.read_bytes()
            for size in (LIMIT - 1, LIMIT, LIMIT + 1, LIMIT + 2):
                with self.subTest(module=module.__name__, size=size):
                    data = original.ljust(size, b" ")
                    stream = io.BytesIO(data)
                    select = Mock(side_effect=StopIteration)
                    with patch.object(sys, "stdin", io.TextIOWrapper(stream)):
                        with self.assertRaises(
                            StopIteration if size <= LIMIT else assets.DownloadError
                        ):
                            if module is network:
                                assets.write_network_worker(self.output, select)
                            else:
                                assets.write_database_worker(select)
                        if size <= LIMIT:
                            select.assert_called_once_with(data)
                        else:
                            select.assert_not_called()
                            self.assertEqual(stream.tell(), LIMIT + 1)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_parent_refuses_overflow_before_parsing_or_starting_a_worker(self):
        for module in (database, network):
            data = module.RELEASE_FILE.read_bytes().ljust(LIMIT + 1)
            path = self.root / "release.json"
            path.write_bytes(data)
            with (
                self.subTest(module=module.__name__),
                patch.object(module, "RELEASE_FILE", path),
                patch("subprocess.Popen", side_effect=AssertionError),
                patch("json.loads", side_effect=AssertionError),
            ):
                with self.assertRaisesRegex(assets.DownloadError, OVERSIZE):
                    module.selection(data)
                with self.assertRaisesRegex(assets.DownloadError, OVERSIZE):
                    module.selection()
                with self.assertRaisesRegex(assets.DownloadError, OVERSIZE):
                    module.download_bounded(data, timeout=10)

    def test_direct_workers_distinguish_overflow_from_incomplete_json_before_http(self):
        with asset_http.environment(self.root, "record"):
            for module, command in (
                (database, ["scripts.database_assets"]),
                (network, ["scripts.network_assets", str(self.output)]),
            ):
                release = module.RELEASE_FILE.read_bytes()
                for data, message in (
                    (release.ljust(LIMIT + 1), OVERSIZE),
                    (b'{"unfinished":', "Invalid asset release JSON"),
                ):
                    with self.subTest(module=module.__name__, size=len(data)):
                        result = subprocess.run(
                            [sys.executable, "-m", *command],
                            cwd=self.root,
                            input=data,
                            capture_output=True,
                            timeout=10,
                        )
                        self.assertEqual(result.returncode, 1)
                        self.assertEqual(result.stdout, b"")
                        self.assertEqual(result.stderr, (message + "\n").encode())
                        self.assertFalse(list(self.root.glob("started-*")))
                        self.assertEqual(list(self.output.iterdir()), [])

    def test_both_original_workers_accept_full_declarations_through_the_limit(self):
        with asset_http.environment(self.root):
            db = database.selection()
            _, expected = asset_http.stage_database(self.root, db)
            net = network.selection()
            _, chart, crds = asset_http.stage_network(self.root, net, network.GATEWAY_CRDS)
            for module, release, output in (
                (database, db, expected),
                (network, net, (chart, crds)),
            ):
                for size in (LIMIT - 1, LIMIT):
                    with self.subTest(module=module.__name__, size=size):
                        data = json.dumps(release).encode().rjust(size)
                        self.assertEqual(module.selection(data), release)
                        self.assertEqual(module.download_bounded(data, timeout=15), output)
