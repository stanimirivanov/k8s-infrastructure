"""Exercise network declaration admission before any HTTP request."""

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.capabilities.network import assets, cli
from src.k8s_infrastructure_provider import assets as provider
from tests.fixtures import asset_http


class NetworkPinTests(unittest.TestCase):
    def test_unknown_fields_fail_before_transfer_on_every_route(self):
        for name in ("cilium", "gateway", "ciliumCRDs"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                release = assets.selection()
                pin = release[name][-1] if name == "ciliumCRDs" else release[name]
                pin["signature"] = "undeclared.sig"
                data = json.dumps(release).encode()
                path = root / "release.json"
                path.write_bytes(data)
                with (
                    patch.object(assets, "RELEASE_FILE", path),
                    redirect_stdout(io.StringIO()) as out,
                ):
                    self.assertEqual(
                        cli.main(
                            [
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
                        ),
                        1,
                    )
                    self.assertIn("networking pin fields", out.getvalue())
                    self.assertNotIn("undeclared.sig", out.getvalue())
                with asset_http.environment(root, "record"):
                    with self.assertRaisesRegex(ValueError, "networking pin fields"):
                        provider.network_assets(
                            release["cilium"], release["gateway"], release["ciliumCRDs"]
                        )
                    with self.assertRaises(subprocess.CalledProcessError) as failed:
                        assets.download_bounded(data, timeout=10)
                    self.assertIn(b"networking pin fields", failed.exception.stderr)
                    self.assertEqual(failed.exception.stdout, b"")
                    self.assertFalse(list(root.glob("started-*")))
