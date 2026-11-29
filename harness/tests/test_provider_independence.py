"""Exercise the provider independence check against Git archives."""

import contextlib
import io
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from harness.provider_independence import verify

ADAPTERS = {"scripts/check_docs.py", "scripts/repository_policy.py"}


class ProviderIndependenceTests(TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())) / "repo"
        self.root.mkdir()
        self.git("init", "--quiet")
        self.write("harness/__init__.py", "")
        self.write("scripts/check_docs.py", "import harness\n")
        self.write("scripts/repository_policy.py", "from harness import check_docs\n")
        self.write("scripts/minimal_bootstrap.py", f"print({'a' * 64!r})\n")
        self.write(
            "tests/test_provider.py",
            "from pathlib import Path\n"
            "from unittest import TestCase\n"
            "class ProviderTest(TestCase):\n"
            "    def test_runs_without_harness(self):\n"
            "        self.assertFalse(Path('harness').exists())\n",
        )

    def git(self, *args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", *args],
            cwd=self.root,
            check=True,
            capture_output=True,
            timeout=10,
        )

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def check_archive(self) -> tuple[int, str, str]:
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", "Provider fixture")
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = verify(self.root, ADAPTERS)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_rejects_a_forbidden_import_below_the_provider_package(self) -> None:
        self.write("scripts/capabilities/invalid.py", "from harness.check_docs import main\n")

        status, _, stderr = self.check_archive()

        self.assertEqual(status, 1)
        self.assertIn("scripts/capabilities/invalid.py:1", stderr)
        self.assertIn("harness.check_docs", stderr)

    def test_runs_native_tests_without_harness_and_keeps_digest(self) -> None:
        status, stdout, stderr = self.check_archive()

        self.assertEqual(status, 0, stderr)
        self.assertIn("Ran 1 test", stderr)
        self.assertIn("Provider source digest matches", stdout)
        self.assertIn("a" * 64, stdout)

    def test_rejects_provider_imports_through_a_compatibility_adapter(self) -> None:
        self.write("scripts/invalid.py", "from . import check_docs\n")
        self.write("tests/test_bad_dependency.py", "import harness\n")

        status, _, stderr = self.check_archive()

        self.assertEqual(status, 1)
        self.assertIn("scripts/invalid.py:1: forbidden provider import scripts.check_docs", stderr)
        self.assertIn("tests/test_bad_dependency.py:1: forbidden provider import harness", stderr)

    def test_rejects_a_changed_digest_before_running_native_tests(self) -> None:
        self.write(
            "scripts/minimal_bootstrap.py",
            "from pathlib import Path\nprint(('a' if Path('harness').exists() else 'b') * 64)\n",
        )

        status, _, stderr = self.check_archive()

        self.assertEqual(status, 1)
        self.assertIn("Provider source digest changed after removing harness/", stderr)
        self.assertNotIn("Ran 1 test", stderr)
