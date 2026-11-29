"""Exercise opt-in adapters through an editor command and real Git commits."""

import shutil
import subprocess
from os import defpath, devnull, environ, pathsep
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[2]
UV_COMMAND = "run --locked --offline python -m harness stage"


class LocalHookTests(TestCase):
    def setUp(self) -> None:
        self.scratch = Path(self.enterContext(TemporaryDirectory()))
        self.checkout = self.scratch / "checkout with spaces"
        self.checkout.mkdir()
        bin_dir = self.scratch / "bin"
        self.executable(
            bin_dir / "uv",
            "printf 'uv: %s\\n' \"$*\"\n"
            "printf 'checkout: %s\\n' \"$PWD\"\n"
            'exit "${FIXTURE_UV_EXIT:-0}"\n',
        )
        self.env = {
            "PATH": f"{bin_dir}{pathsep}{environ.get('PATH', defpath)}",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": devnull,
        }

    def executable(self, path: Path, script: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{script}", encoding="utf-8")
        path.chmod(0o755)

    def adapter(self, name: str) -> Path:
        relative = Path("harness/hooks") / name
        path = self.checkout / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, path)
        return path

    def test_editor_runs_edit_stage_from_outside_checkout_and_preserves_status(
        self,
    ) -> None:
        result = subprocess.run(
            [str(self.adapter("edit"))],
            cwd=self.scratch,
            env={**self.env, "FIXTURE_UV_EXIT": "23"},
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertEqual(result.stdout, f"uv: {UV_COMMAND} edit\ncheckout: {self.checkout}\n")

    def git(
        self, *arguments: str, check: bool = True, uv_exit: int = 0
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "git",
                "-c",
                "user.name=Hook Fixture",
                "-c",
                "user.email=hooks@example.invalid",
                "-c",
                "commit.gpgSign=false",
                *arguments,
            ],
            cwd=self.checkout,
            env={**self.env, "FIXTURE_UV_EXIT": str(uv_exit)},
            capture_output=True,
            text=True,
            timeout=5,
            check=check,
        )

    def test_git_registration_preserves_developer_hook_on_enable_and_removal(
        self,
    ) -> None:
        self.git("init", "--quiet", "--template=")
        self.git("config", "--local", "core.hooksPath", ".git/custom hooks")
        developer_hook = self.checkout / ".git/custom hooks/pre-commit"
        self.executable(
            developer_hook,
            "printf 'developer hook\\n'\n"
            'for hook in ".git/pre-commit.d"/*; do\n'
            '    [ -x "$hook" ] || continue\n'
            '    "$hook" || exit "$?"\n'
            "done\n",
        )
        config = self.checkout / ".git/config"
        config_before = config.read_bytes()
        developer_hook_before = developer_hook.read_bytes()
        commit = ("commit", "--quiet", "--allow-empty", "-m")
        stage_output = f"uv: {UV_COMMAND} commit\ncheckout: {self.checkout}\n"

        disabled = self.git(*commit, "before enabling")
        self.assertEqual(disabled.stdout + disabled.stderr, "developer hook\n")

        self.adapter("commit")
        registration = self.checkout / ".git/pre-commit.d/harness"
        self.executable(registration, "./harness/hooks/commit\n")
        enabled = self.git(*commit, "enabled")
        self.assertEqual(enabled.stdout + enabled.stderr, f"developer hook\n{stage_output}")
        self.assertEqual(config.read_bytes(), config_before)
        self.assertEqual(developer_hook.read_bytes(), developer_hook_before)

        previous_head = self.git("rev-parse", "HEAD").stdout
        rejected = self.git(*commit, "rejected", check=False, uv_exit=23)
        self.assertEqual(rejected.returncode, 1)
        self.assertEqual(rejected.stdout + rejected.stderr, f"developer hook\n{stage_output}")
        self.assertEqual(self.git("rev-parse", "HEAD").stdout, previous_head)

        registration.unlink()
        disabled = self.git(*commit, "after removal", uv_exit=23)
        self.assertEqual(disabled.stdout + disabled.stderr, "developer hook\n")
        self.assertEqual(config.read_bytes(), config_before)
        self.assertEqual(developer_hook.read_bytes(), developer_hook_before)

    def test_git_hooks_path_does_not_enable_adapters(self) -> None:
        shutil.copytree(ROOT / "harness/hooks", self.checkout / "harness/hooks")
        self.git("init", "--quiet", "--template=")
        self.git("config", "--local", "core.hooksPath", "harness/hooks")

        result = self.git(
            "commit",
            "--quiet",
            "--allow-empty",
            "-m",
            "unconfigured",
            check=False,
            uv_exit=23,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout + result.stderr, "")
