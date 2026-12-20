"""Exercise the same offline contract in archives and installed distributions."""

import shutil
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import configuration_check, local_kind
from src.k8s_infrastructure_provider import configuration

ROOT = Path(__file__).resolve().parents[1]
SUCCESS = (
    "Validated Perfeng and isolated consumer kind profiles, official Argo CD v3.5.2 bootstrap "
    "and Argo Workflows v4.1.5 selection."
)


class ConfigurationTests(unittest.TestCase):
    def test_check_uses_only_selected_files(self):
        with (
            patch("subprocess.Popen", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
        ):
            self.assertEqual(
                configuration.validate(ROOT, node_image=local_kind.NODE_IMAGE), SUCCESS
            )
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(configuration_check.main(), 0)
            self.assertEqual(output.getvalue(), SUCCESS + "\n")

    def test_refuses_changes_in_selected_tree(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        shutil.copytree(ROOT / "clusters/local-kind", root / "clusters/local-kind")
        cases = [
            (
                "minimal-demo/profile.yaml",
                "kindest/node:",
                "foreign/node:",
                "Isolated consumer profile differs",
            ),
            ("isolated-network-local/cilium-values.yaml", "6443", "6444", "Networking exposure"),
            (
                "isolated-network-local/database/releases.json",
                "cnpg-1.30.1.yaml",
                "other.yaml",
                "Database assets require official",
            ),
            (
                "perfeng-local/addons/argocd/kustomization.yaml",
                "/install.yaml",
                "/other.yaml",
                "Argo CD",
            ),
            ("isolated-local/addons/argo/releases.json", "v3.5.2", "v3.5.1", "coordinated review"),
            (
                "perfeng-local/addons/argo-workflows/release.json",
                "v4.1.5",
                "v4.1.4",
                "coordinated review",
            ),
            (
                "perfeng-local/addons/argo-workflows/namespace.yaml",
                "v4.1.5",
                "v4.1.4",
                "namespace identity",
            ),
        ]
        for relative, old, new, diagnostic in cases:
            with self.subTest(path=relative):
                path = root / "clusters/local-kind" / relative
                original = path.read_text()
                self.assertIn(old, original)
                path.write_text(original.replace(old, new))
                try:
                    with (
                        patch.object(configuration_check, "ROOT", root),
                        patch("subprocess.Popen", side_effect=AssertionError),
                        patch("socket.socket", side_effect=AssertionError),
                    ):
                        with self.assertRaisesRegex(ValueError, diagnostic):
                            configuration.validate(root, node_image=local_kind.NODE_IMAGE)
                        with (
                            self.assertRaisesRegex(ValueError, diagnostic),
                            redirect_stdout(StringIO()) as output,
                        ):
                            configuration_check.main()
                        self.assertEqual(output.getvalue(), "")
                finally:
                    path.write_text(original)
