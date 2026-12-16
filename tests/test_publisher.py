"""Exercise the released CNPG signature with sockets disabled."""

import base64
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.capabilities.database import assets as database
from scripts.capabilities.network import assets as network
from src.k8s_infrastructure_provider import assets
from src.k8s_infrastructure_provider.assets import _publisher
from tests.fixtures import asset_http


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("network access")))
        self.pins = database.selection()["assets"]

    def test_only_the_reviewed_cnpg_release_has_a_trusted_signature(self):
        self.assertEqual(
            assets.verify_publisher_pin(self.pins["cnpg"]), "cloudnative-pg/cloudnative-pg"
        )
        net = network.selection()
        for pin in [
            self.pins["barman"],
            self.pins["cert-manager"],
            self.pins["kind-storage"],
            net["cilium"],
            net["gateway"],
            *net["ciliumCRDs"],
        ]:
            with self.subTest(url=pin["url"]):
                self.assertIsNone(assets.verify_publisher_pin(pin))

    def test_digest_alone_cannot_replace_the_declared_cnpg_proof(self):
        changed = b"kind: ConfigMap"
        pin = self.pins["cnpg"] | {"sha256": hashlib.sha256(changed).hexdigest()}
        with self.assertRaisesRegex(ValueError, "signature"):
            database.parse(changed, pin)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            database.parse(changed, self.pins["cnpg"])

    def test_changed_pin_in_the_original_database_worker_is_refused_before_yaml(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        release = database.selection()
        original = release["assets"]["cnpg"].copy()
        asset_http.stage_database(directory, release)
        release["assets"]["cnpg"] = original
        asset_http.stage(directory, original, b"invalid: [")
        with (
            asset_http.environment(directory),
            self.assertRaises(subprocess.CalledProcessError) as failed,
        ):
            database.download_bounded(json.dumps(release).encode(), timeout=12)
        self.assertEqual(failed.exception.stdout, b"")
        self.assertEqual(
            failed.exception.stderr, b"Upstream publisher signature missing or invalid\n"
        )

    def test_digest_only_asset_checks_report_integrity_separately(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        release = network.selection()
        asset_http.stage_network(directory, release, network.GATEWAY_CRDS)
        with asset_http.environment(directory), redirect_stdout(io.StringIO()) as out:
            network.download(release=release)
        self.assertIn("SHA-256 verified", out.getvalue())
        self.assertIn("24 digest-only", out.getvalue())

    def test_unrelated_public_key_cannot_authenticate_the_release(self):
        # A different valid P-256 key from Sigstore's public trust root (Rekor).
        other = b"""-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE2G2Y+2tabdTV5BcGiBIx0a9fAFwr
kBbmLSGtks4L3qX6yYY0zufBnhC8Ur/iy55GhWP/9A/bY2LhC30M9+RYtw==
-----END PUBLIC KEY-----"""
        with (
            patch.object(_publisher, "_PUBLIC_KEY", other),
            self.assertRaisesRegex(assets.DownloadError, "signature"),
        ):
            assets.verify_publisher_pin(self.pins["cnpg"])

    def test_declared_signature_cannot_disappear_or_change(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        proof = root / "cnpg-1.30.1.sig"
        original = Path(_publisher.__file__).with_name(proof.name).read_bytes()
        with patch.object(_publisher, "files", return_value=root):
            altered = bytearray(base64.b64decode(original))
            altered[-1] ^= 1
            for value in (None, base64.b64encode(altered), b"x" * 257):
                if value is not None:
                    proof.write_bytes(value)
                with self.assertRaisesRegex(assets.DownloadError, "signature"):
                    assets.verify_publisher_pin(self.pins["cnpg"])
            proof.write_bytes(original)
            self.assertEqual(
                assets.verify_publisher_pin(self.pins["cnpg"]), "cloudnative-pg/cloudnative-pg"
            )

    def test_inconsistent_release_cannot_borrow_the_trusted_key(self):
        for version in ("1.30.0", "1.30.2"):
            with self.assertRaisesRegex(ValueError, "signature"):
                assets.verify_publisher_pin(self.pins["cnpg"] | {"version": version})

    def test_unknown_proof_declaration_cannot_be_ignored(self):
        for pin in (network.selection()["cilium"], self.pins["cnpg"]):
            with self.assertRaisesRegex(ValueError, "signature"):
                assets.verify_publisher_pin(pin | {"signature": "missing.sig"})
