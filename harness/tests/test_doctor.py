"""Exercise the clone-time Make entry point with only local tool fixtures."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("Makefile", "pyproject.toml", ".python-version"):
            shutil.copyfile(ROOT / name, self.root / name)
        shutil.copytree(
            ROOT / "harness",
            self.root / "harness",
            ignore=shutil.ignore_patterns("tests", "__pycache__"),
        )
        (self.root / "python3").symlink_to(sys.executable)
        self.tool("git", 'echo "git version 2.45.0"')
        version = {"clientVersion": {"gitVersion": "v1.35.0"}, "kustomizeVersion": "v5.7.1"}
        self.tool(
            "kubectl",
            f"""test "$*" = "version --client -o json" || exit 1
echo '{json.dumps(version)}'""",
        )

    def tool(self, name, body):
        path = self.root / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o700)

    def doctor(self):
        make = shutil.which("make")
        if not make:
            self.fail("GNU Make is required for the doctor entry point")
        result = subprocess.run(
            [make, "doctor"],
            cwd=self.root,
            timeout=15,
            env={"PATH": str(self.root), "HOME": str(self.root)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.assertFalse((self.root / ".venv").exists())
        return result

    def test_missing_helm_and_wrong_uv_reported_together(self):
        self.tool("uv", 'test "$*" = "--version" || { : > unexpected; exit 1; }\necho "uv 0.13.7"')
        result = self.doctor()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Helm v4.1.4", result.stdout)
        self.assertIn("missing", result.stdout)
        self.assertIn("uv 0.12.5", result.stdout)
        self.assertIn("0.13.7", result.stdout)
        self.assertFalse((self.root / "unexpected").exists())

    def pinned_uv(self, python="3.12.14"):
        self.tool(
            "uv",
            f"""case "$*" in
  --version) echo "uv 0.12.5 (x86_64-unknown-linux-gnu)" ;;
  "python find --offline --no-python-downloads --show-version") echo "{python}" ;;
  *) exit 1 ;;
esac""",
        )

    def test_pinned_tools_need_no_project_environment(self):
        self.pinned_uv()
        self.tool(
            "helm",
            """test "$*" = "version --template {{.Version}}" || exit 1
echo v4.1.4""",
        )
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        for version in (
            "GNU Make",
            "git version",
            "uv 0.12.5",
            "Python 3.12.14",
            "Helm v4.1.4",
            "kubectl v1.35.0",
            "Kustomize v5.7.1",
        ):
            self.assertIn(version, result.stdout)

    def test_rejects_near_matches_and_reports_both_renderer_versions(self):
        self.pinned_uv("3.13.1")
        self.tool("helm", "echo v4.1.40")
        self.tool(
            "kubectl",
            """echo '{"clientVersion":{"gitVersion":"v1.35.1"},"kustomizeVersion":"v5.7.2"}'""",
        )
        result = self.doctor()
        self.assertNotEqual(result.returncode, 0)
        for version in ("v4.1.40", "v1.35.1", "v5.7.2", "3.13.1"):
            self.assertIn(version, result.stdout)

    def test_missing_tools_are_reported_without_exposing_native_diagnostics(self):
        self.tool("kubectl", "echo private-detail >&2; exit 1")
        result = self.doctor()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("uv 0.12.5 required, found missing from PATH", result.stdout)
        self.assertIn("kubectl v1.35.0", result.stdout)
        self.assertNotIn("private-detail", result.stdout)

    def test_doctor_tracks_the_project_renderer_pins(self):
        project = self.root / "pyproject.toml"
        project.write_text(project.read_text().replace('helm = "v4.1.4"', 'helm = "v4.2.0"'))
        self.pinned_uv()
        self.tool("helm", "echo v4.1.4")
        result = self.doctor()
        self.assertIn("Helm v4.2.0 required, found v4.1.4", result.stdout)
