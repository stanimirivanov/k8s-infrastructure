"""Exercise manual stages and the executable inventory through the harness CLI."""

import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[2]


class ManualHarnessTests(TestCase):
    def setUp(self) -> None:
        self.checkout = Path(self.enterContext(TemporaryDirectory())) / "checkout"
        shutil.copytree(
            ROOT,
            self.checkout,
            symlinks=True,
            ignore=shutil.ignore_patterns(
                ".git", ".venv", ".local", ".terraform", ".ruff_cache", "__pycache__"
            ),
        )
        subprocess.run(["git", "init", "--quiet", str(self.checkout)], check=True)

    def harness(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "harness", *arguments],
            cwd=self.checkout,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_sprawl_rejects_unregistered_python_module_without_executable_mode(self) -> None:
        path = self.checkout / "scripts/extra_cli.py"
        path.write_text('if "__main__" == __name__:\n    print("unregistered")\n', encoding="utf-8")
        path.chmod(0o644)

        result = self.harness("check", "script-sprawl")

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("script-sprawl: scripts/extra_cli.py", result.stderr)
        self.assertIn("unregistered runnable Python module", result.stderr)
        self.assertIn("harness/manifest.toml", result.stderr)
        self.assertIn("harness/README.md#repair-script-sprawl-violations", result.stderr)

    def test_sprawl_rejects_inline_shell_added_to_an_approved_ci_step(self) -> None:
        workflow = self.checkout / ".github/workflows/validate.yml"
        source = workflow.read_text(encoding="utf-8").replace(
            "- run: make verify", "- run: make verify && echo 'unreviewed shell'"
        )
        workflow.write_text(source, encoding="utf-8")

        result = self.harness("check", "script-sprawl")

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("script-sprawl: .github/workflows/validate.yml", result.stderr)
        self.assertIn("inline shell", result.stderr)
        self.assertIn("python -m harness", result.stderr)

    def test_sprawl_rejects_new_executable_files_and_named_task_targets(self) -> None:
        file = self.checkout / "scripts/new-tool"
        file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        file.chmod(0o755)
        with (self.checkout / "Makefile").open("a", encoding="utf-8") as target:
            target.write("\nnew-check:\n\t@true\n")
        with (self.checkout / "justfile").open("a", encoding="utf-8") as target:
            target.write("\nalias new-check := kind::plan\n")

        result = self.harness("check", "script-sprawl")

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("scripts/new-tool: unregistered executable file", result.stderr)
        self.assertIn("Makefile: unregistered Make target 'new-check'", result.stderr)
        self.assertIn("justfile: unregistered Just target 'new-check'", result.stderr)

    def test_manifest_lint_rejects_an_invalid_ci_entry(self) -> None:
        manifest = self.checkout / "harness/manifest.toml"
        source = manifest.read_text(encoding="utf-8")
        manifest.write_text(
            source.replace('kind = "declarative", command', 'kind = "unknown", command', 1),
            encoding="utf-8",
        )

        result = self.harness("lint")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("inventory.ci", result.stderr)
        self.assertIn("offline-plan / actions/checkout", result.stderr)
        self.assertIn("kind", result.stderr)

    def test_edit_runs_fast_lint_and_sprawl(self) -> None:
        result = self.harness("stage", "edit")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("fast-lint: passed", result.stdout)
        self.assertIn("script-sprawl: passed", result.stdout)
        self.assertNotIn("markdown-links: passed", result.stdout)
        self.assertNotIn("focused-tests: passed", result.stdout)

    def test_commit_runs_manifest_documentation_and_focused_tests(self) -> None:
        result = self.harness("stage", "commit")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for check_id in (
            "fast-lint",
            "script-sprawl",
            "manifest-lint",
            "markdown-links",
            "repository-policy",
            "focused-tests",
        ):
            self.assertIn(f"{check_id}: passed", result.stdout)

    def test_edit_preserves_native_lint_diagnostics(self) -> None:
        path = self.checkout / "scripts/broken_lint.py"
        path.write_text("unexpected_name()\n", encoding="utf-8")

        result = self.harness("stage", "edit")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("F821", result.stdout + result.stderr)
        self.assertIn("scripts/broken_lint.py", result.stdout + result.stderr)
        self.assertIn("fast-lint: pyproject.toml", result.stderr)
        self.assertIn("Fix:", result.stderr)
        self.assertIn("docs/development/harness.md#manual-stages", result.stderr)

    def test_edit_reports_unavailable_ruff_as_incomplete(self) -> None:
        result = subprocess.run(
            [sys.executable, "-E", "-S", "-m", "harness", "stage", "edit"],
            cwd=self.checkout,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("fast-lint: pyproject.toml: incomplete: Ruff is unavailable", result.stderr)
        self.assertIn("make bootstrap", result.stderr)
        self.assertNotIn("fast-lint: passed", result.stdout)
