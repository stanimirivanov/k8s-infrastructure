"""Exercise the hosted fixture command with a local download substitute."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class HostedFixtureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.scratch = Path(temp.name)
        tools = self.scratch / "tools"
        tools.mkdir()
        curl = tools / "curl"
        curl.write_text(
            "#!/bin/sh\n"
            'while [ "$1" != --output ]; do shift; done\n'
            "printf 'invalid artifact' > \"$2\"\n",
            encoding="utf-8",
        )
        curl.chmod(0o700)
        self.destination = self.scratch / "fixture"
        self.destination.mkdir(mode=0o700)
        self.env = os.environ | {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}

    def stage(self, fixture: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "harness.hosted_fixtures", fixture, self.destination],
            cwd=ROOT,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    def test_bad_provider_checksum_prevents_mirror_publication(self):
        result = self.stage("kind-provider")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "terraform-provider-kind_0.0.4_linux_amd64.zip: SHA-256 mismatch", result.stderr
        )
        self.assertFalse((self.destination / "opentofu.tfrc").exists())
        self.assertEqual(list(self.destination.rglob("*.zip")), [])

    def test_download_failure_keeps_native_status_and_leaves_no_binary(self):
        curl = self.scratch / "tools" / "curl"
        curl.write_text(
            '#!/bin/sh\nprintf "curl: fixture unavailable\\n" >&2\nexit 22\n',
            encoding="utf-8",
        )
        result = self.stage("kubectl")
        self.assertEqual(result.returncode, 22)
        self.assertIn("curl: fixture unavailable", result.stderr)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_bad_just_checksum_prevents_extraction(self):
        result = self.stage("just")
        self.assertEqual(result.returncode, 1)
        self.assertIn("just-1.59.0-x86_64-unknown-linux-musl.tar.gz: FAILED", result.stdout)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_bad_argo_manifest_prevents_publication(self):
        result = self.stage("baseline-argocd")
        self.assertEqual(result.returncode, 1)
        self.assertIn("install.yaml: SHA-256 mismatch", result.stderr)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_provider_refuses_a_redirected_mirror_destination(self):
        outside = self.scratch / "outside"
        outside.mkdir()
        (self.destination / "mirror").symlink_to(outside, target_is_directory=True)
        result = self.stage("kind-provider")
        self.assertEqual(result.returncode, 1)
        self.assertIn("mirror already exists", result.stderr)
        self.assertEqual(list(outside.iterdir()), [])

    def test_just_ledger_must_name_the_reviewed_archive(self):
        cli = self.scratch / "harness/hosted_fixtures.py"
        cli.parent.mkdir()
        shutil.copyfile(ROOT / "harness/hosted_fixtures.py", cli)
        ledger = self.scratch / "clusters/local-kind/iac-pilot/just-linux-amd64.sha256"
        ledger.parent.mkdir(parents=True)
        ledger.write_text(f"{'0' * 64}  unrelated.tar.gz\n", encoding="utf-8")

        result = subprocess.run(
            [sys.executable, cli, "just", self.destination],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "checksum must name just-1.59.0-x86_64-unknown-linux-musl.tar.gz", result.stderr
        )
        self.assertEqual(list(self.destination.iterdir()), [])
