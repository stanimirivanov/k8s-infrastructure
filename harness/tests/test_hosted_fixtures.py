"""Exercise hosted staging with a local download substitute."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from harness import hosted_fixtures
from harness.__main__ import main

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
        self.env = os.environ | {
            "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
            "LC_ALL": "C",
        }

    def stage(self, fixture: str, *, root: Path = ROOT) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "harness", "hosted-stage", fixture, self.destination],
            cwd=root,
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

    def test_provider_mirror_configuration_preserves_literal_path(self):
        destination = self.scratch / 'fixture-${checked}-%{checked}-"'
        destination.mkdir(mode=0o700)
        provider = replace(
            hosted_fixtures._PROVIDER_ARCHIVE,
            sha256=hashlib.sha256(b"invalid artifact").hexdigest(),
        )
        with (
            patch.object(hosted_fixtures, "_PROVIDER_ARCHIVE", provider),
            patch.dict(os.environ, self.env),
            patch.object(
                sys, "argv", ["harness", "hosted-stage", "kind-provider", str(destination)]
            ),
        ):
            self.assertEqual(main(), 0)

        config = (destination / "opentofu.tfrc").read_text(encoding="utf-8")
        path = config.splitlines()[2].partition("=")[2]
        self.assertEqual(json.loads(path), str(destination / "mirror"))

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

    def test_oversized_downloads_keep_curl_status_and_leave_no_files(self):
        curl = self.scratch / "tools" / "curl"
        curl.write_text(
            "#!/bin/sh\n"
            'while [ "$#" -gt 0 ]; do\n'
            '  case "$1" in\n'
            "    --max-filesize) limit=$2; shift ;;\n"
            "    --output) output=$2; shift ;;\n"
            "  esac\n"
            "  shift\n"
            "done\n"
            '[ "$limit" = "$EXPECTED_LIMIT" ] || exit 99\n'
            'printf "partial fixture" > "$output"\n'
            'printf "curl: Maximum file size exceeded\\n" >&2\n'
            "exit 63\n",
            encoding="utf-8",
        )
        for fixture, limit in (
            ("just", 3_000_000),
            ("kind", 12_000_000),
            ("kubectl", 60_000_000),
            ("kind-provider", 17_000_000),
            ("baseline-argocd", 2_000_000),
        ):
            with self.subTest(fixture=fixture):
                self.env["EXPECTED_LIMIT"] = str(limit)
                result = self.stage(fixture)
                self.assertEqual(result.returncode, 63, result.stderr)
                self.assertIn("curl: Maximum file size exceeded", result.stderr)
                self.assertEqual(list(self.destination.iterdir()), [])

    def test_missing_curl_reports_incomplete_with_shell_status(self):
        self.env["PATH"] = str(self.scratch / "empty-path")
        result = self.stage("kubectl")

        self.assertEqual(result.returncode, 127)
        self.assertIn("incomplete: curl", result.stderr)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_download_diagnostics_are_bounded_without_losing_status(self):
        self.env["FIXTURE_PYTHON"] = sys.executable
        curl = self.scratch / "tools" / "curl"
        curl.write_text(
            "#!/bin/sh\n"
            'exec "$FIXTURE_PYTHON" -c '
            '\'import sys; sys.stderr.write("curl: " + "X" * 700000); sys.exit(22)\'\n',
            encoding="utf-8",
        )

        result = self.stage("kubectl")
        self.assertEqual(result.returncode, 22)
        self.assertTrue(result.stderr.startswith("curl: "))
        self.assertLess(len(result.stderr), 600_000)
        self.assertIn("[Native diagnostic output truncated.]", result.stderr)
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
        shutil.copytree(ROOT / "harness", self.scratch / "harness")
        ledger = self.scratch / "clusters/local-kind/iac-pilot/just-linux-amd64.sha256"
        ledger.parent.mkdir(parents=True)
        ledger.write_text(f"{'0' * 64}  unrelated.tar.gz\n", encoding="utf-8")

        result = self.stage("just", root=self.scratch)

        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "checksum must name just-1.59.0-x86_64-unknown-linux-musl.tar.gz", result.stderr
        )
        self.assertEqual(list(self.destination.iterdir()), [])
