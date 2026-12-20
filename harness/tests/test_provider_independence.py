"""Exercise the provider independence check against Git archives."""

import contextlib
import io
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from harness.provider_independence import verify

ADAPTERS = {"scripts/check_docs.py", "scripts/repository_policy.py"}
DIGEST = "sha256:" + "a" * 64


class ProviderIndependenceTests(TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())) / "repo"
        self.root.mkdir()
        self.git("init", "--quiet")
        self.write("harness/__init__.py", "")
        self.write("scripts/check_docs.py", "import harness\n")
        self.write("scripts/repository_policy.py", "from harness import check_docs\n")
        self.write("scripts/configuration_check.py", "print('validated')\n")
        self.write("scripts/minimal_bootstrap.py", f"print({DIGEST!r})\n")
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
            [
                "git",
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.test",
                "-c",
                "commit.gpgSign=false",
                "-c",
                f"core.hooksPath={os.devnull}",
                *args,
            ],
            cwd=self.root,
            check=True,
            capture_output=True,
            timeout=10,
            env={
                "PATH": os.environ.get("PATH", os.defpath),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_ATTR_NOSYSTEM": "1",
            },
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
        self.assertIn(DIGEST, stdout)

    def test_git_fixture_ignores_ambient_signing_and_hooks(self) -> None:
        hooks = self.root.parent / "hooks"
        hooks.mkdir()
        hook = hooks / "pre-commit"
        hook.write_text("#!/bin/sh\nexit 23\n", encoding="utf-8")
        hook.chmod(0o700)
        config = self.root.parent / "gitconfig"
        config.write_text(
            f"[core]\n\thooksPath = {hooks}\n"
            "[commit]\n\tgpgSign = true\n[gpg]\n\tprogram = /bin/false\n",
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}):
            self.git("init", "--quiet")
            self.git("add", "--all")
            self.git("commit", "--quiet", "-m", "Provider fixture")

    def test_archive_uses_the_requested_checkout_despite_ambient_git_overrides(self) -> None:
        with patch.dict(os.environ, {"GIT_DIR": str(self.root.parent / "another-git-dir")}):
            status, stdout, stderr = self.check_archive()

        self.assertEqual(status, 0, stderr)
        self.assertIn(DIGEST, stdout)

    def test_rejects_a_digest_without_the_sha256_prefix(self) -> None:
        self.write("scripts/minimal_bootstrap.py", f"print({'a' * 64!r})\n")

        status, _, stderr = self.check_archive()

        self.assertEqual(status, 1)
        self.assertIn("Provider source-digest did not return one SHA-256.", stderr)

    def test_preserves_a_failed_digest_command_status_and_diagnostics(self) -> None:
        self.write(
            "scripts/minimal_bootstrap.py",
            "import sys\nprint('profile unreadable', file=sys.stderr)\nraise SystemExit(19)\n",
        )

        status, _, stderr = self.check_archive()

        self.assertEqual(status, 19)
        self.assertIn("profile unreadable", stderr)
        self.assertIn("source-digest exited with status 19", stderr)
        self.assertNotIn("did not return one SHA-256", stderr)

    def test_runs_native_subprocesses_with_only_the_documented_fixture_environment(self) -> None:
        self.write(
            "tests/test_subprocess.py",
            "import subprocess, sys\n"
            "from unittest import TestCase\n"
            "class ProviderSubprocessTest(TestCase):\n"
            "    def test_child_environment(self):\n"
            "        subprocess.run([sys.executable, '-c', "
            '"import importlib.util, os; '
            "assert importlib.util.find_spec('harness') is None; "
            "assert 'ARCHIVE_FIXTURE_SECRET' not in os.environ; "
            "assert os.environ['KIND_TEST_QUALIFIED_CHECKOUT'] == 'qualified-fixture'\"], "
            "check=True)\n",
        )

        environment = {
            "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
            "ARCHIVE_FIXTURE_SECRET": "not-for-native-diagnostics",
            "KIND_TEST_QUALIFIED_CHECKOUT": "qualified-fixture",
        }
        with patch.dict(os.environ, environment):
            status, _, stderr = self.check_archive()

        self.assertEqual(status, 0, stderr)
        self.assertIn("Ran 2 tests", stderr)

    def test_rejects_provider_imports_through_a_compatibility_adapter(self) -> None:
        self.write("scripts/invalid.py", "from . import check_docs\n")
        self.write("tests/test_bad_dependency.py", "import harness\n")

        status, _, stderr = self.check_archive()

        self.assertEqual(status, 1)
        self.assertIn("scripts/invalid.py:1: forbidden provider import scripts.check_docs", stderr)
        self.assertIn("tests/test_bad_dependency.py:1: forbidden provider import harness", stderr)

    def test_rejects_literal_dynamic_imports_in_unexercised_provider_source(self) -> None:
        self.write(
            "scripts/dynamic_dependency.py",
            "import importlib\n"
            "import importlib as loader\n"
            "from importlib import import_module as load\n"
            "def dependencies():\n"
            "    importlib.import_module('harness.check_docs')\n"
            "    loader.import_module('scripts.check_docs')\n"
            "    load('.repository_policy', package=__package__)\n"
            "    __import__('harness.repository_policy')\n"
            "    __import__('scripts', fromlist=['repository_policy'])\n",
        )

        status, _, stderr = self.check_archive()

        self.assertEqual(status, 1)
        for line, module in (
            (5, "harness.check_docs"),
            (6, "scripts.check_docs"),
            (7, "scripts.repository_policy"),
            (8, "harness.repository_policy"),
            (9, "scripts.repository_policy"),
        ):
            self.assertIn(
                f"scripts/dynamic_dependency.py:{line}: forbidden provider import {module}", stderr
            )

    def test_refuses_a_commit_with_provider_python_excluded_from_the_archive(self) -> None:
        paths = ("scripts/excluded.py", "src/k8s_infrastructure_provider/assets/_transport.py")
        self.write(".gitattributes", "".join(f"{path} export-ignore\n" for path in paths))
        for path in paths:
            self.write(path, "import harness\n")

        status, _, stderr = self.check_archive()

        self.assertEqual(status, 1)
        for path in paths:
            self.assertIn(f"{path}: committed Python source missing from archive", stderr)

    def test_rejects_qualification_imports_and_rewritten_package_data(self) -> None:
        path = "src/k8s_infrastructure_qualification/nested/rule.py"
        self.write(path, "import harness\n")
        status, _, stderr = self.check_archive()
        self.assertEqual(status, 1)
        self.assertIn(path, stderr)
        self.write(path, "pass\n")
        data = "src/k8s_infrastructure_qualification/nested/input.json"
        self.write(data, '"$Format:%H$"')
        self.write(".gitattributes", f"{data} export-subst\n")
        status, _, stderr = self.check_archive()
        self.assertEqual(status, 1)
        self.assertIn(data, stderr)

    def test_refuses_omitted_provider_package_data(self) -> None:
        path = "src/k8s_infrastructure_provider/assets/kind-storage.yaml"
        self.write(".gitattributes", f"{path} export-ignore\n")
        self.write(path, "kind: Deployment\n")
        status, _, stderr = self.check_archive()
        self.assertEqual(status, 1)
        self.assertIn(path, stderr)

    def test_rejects_a_changed_digest_before_running_native_tests(self) -> None:
        self.write(
            "scripts/minimal_bootstrap.py",
            "from pathlib import Path\n"
            "print('sha256:' + ('a' if Path('harness').exists() else 'b') * 64)\n",
        )

        status, _, stderr = self.check_archive()

        self.assertEqual(status, 1)
        self.assertIn("Provider source digest changed after removing harness/", stderr)
        self.assertNotIn("Ran 1 test", stderr)

    def test_requires_identical_configuration_results_without_harness(self) -> None:
        self.write(
            "scripts/configuration_check.py",
            "from pathlib import Path\nprint(Path('harness').exists())\n",
        )
        status, _, stderr = self.check_archive()
        self.assertEqual(status, 1)
        self.assertIn("configuration changed after removing harness/", stderr)
        self.assertNotIn("Ran 1 test", stderr)

    def test_returns_configuration_refusal_before_native_tests(self) -> None:
        self.write(
            "scripts/configuration_check.py",
            "import sys\nprint('invalid image', file=sys.stderr)\nraise SystemExit(17)\n",
        )
        status, _, stderr = self.check_archive()
        self.assertEqual(status, 17)
        self.assertIn("invalid image", stderr)
        self.assertNotIn("Ran 1 test", stderr)
