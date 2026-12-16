"""Check database resource admission with matching offline artifact digests."""

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.capabilities.database import assets as database
from src.k8s_infrastructure_provider import assets
from tests.fixtures import asset_http

FIRST = b"apiVersion: v1\nkind: ConfigMap\nmetadata: {name: first}\n"
SECOND = FIRST.replace(b"first", b"second")
INVALID = (
    b"",
    b"---\n",
    b"null",
    b"private-scalar",
    b"[]",
    b"private: [",
    b"{}",
    FIRST.replace(b"v1", b"null"),
    FIRST.replace(b"ConfigMap", b"123"),
    FIRST.replace(b"{name: first}", b"[]"),
    FIRST.replace(b"first", b"' '"),
    FIRST + b"---\n",
    FIRST + b"---\nprivate-scalar",
    FIRST + b"---\nprivate: [",
)
ERROR = "Invalid database resource documents"


class DatabaseDocumentTests(unittest.TestCase):
    def test_matching_digest_does_not_admit_invalid_documents(self):
        pin = database.selection()["assets"]["barman"]
        for data in INVALID:
            with self.subTest(data=data):
                current = pin | {"sha256": hashlib.sha256(data).hexdigest()}
                with self.assertRaisesRegex(assets.DownloadError, f"^{ERROR}$"):
                    assets.parse_database_asset(data, current)
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    assets.parse_database_asset(data, pin)

    def test_batch_and_original_worker_refuse_the_whole_stream_or_preserve_order(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(asset_http.environment(directory))
        release = database.selection()
        _, expected = asset_http.stage_database(directory, release)
        pin = release["assets"]["cert-manager"]
        for data in INVALID:
            with self.subTest(data=data):
                asset_http.stage(directory, pin, data)
                with self.assertRaisesRegex(assets.DownloadError, f"^{ERROR}$"):
                    assets.database_assets(release["assets"], release["images"], quiet=True)
                with self.assertRaises(subprocess.CalledProcessError) as failed:
                    database.download_bounded(json.dumps(release).encode(), timeout=10)
                self.assertEqual(failed.exception.stdout, b"")
                self.assertEqual(failed.exception.stderr, (ERROR + "\n").encode())
                self.assertEqual(failed.exception.returncode, 1)

        data = b"---\n" + FIRST + b"---\n" + SECOND
        asset_http.stage(directory, pin, data)
        expected["cert-manager"] = [
            {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": name}}
            for name in ("first", "second")
        ]
        self.assertEqual(database.parse(data, pin), expected["cert-manager"])
        self.assertEqual(database.download(release=release, quiet=True), expected)
        self.assertEqual(
            database.download_bounded(json.dumps(release).encode(), timeout=10), expected
        )
