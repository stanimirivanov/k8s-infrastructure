"""Exercise the locked installation matrix from an unrelated caller."""

import shutil
import sys
from pathlib import Path
from zipfile import ZipFile

from tests.fixtures import asset_http

from .installation.archive import ReviewedCase
from .installation.fixtures import stage_asset_cases
from .installation.transfer import WHEEL_TRANSFER_PROBE
from .installation.wheel import WHEEL_MEMBERS


class InstallablePackageTests(ReviewedCase):
    def test_editable_and_staged_runtime_use_the_locked_environment(self) -> None:
        environment = self.root / "editable"
        staged = self.root / "legacy"
        staged.mkdir()
        for name in (".python-version", "pyproject.toml", "uv.lock"):
            shutil.copyfile(self.source / name, staged / name)
        self.command(
            "uv",
            "--no-config",
            "sync",
            "--locked",
            "--no-install-project",
            cwd=self.source,
            environment=environment,
        )
        self.command(
            "uv",
            "--no-config",
            "sync",
            "--check",
            "--locked",
            "--no-install-project",
            cwd=staged,
            environment=environment,
        )
        self.command(
            "uv", "--no-config", "sync", "--locked", cwd=self.source, environment=environment
        )
        self.check_reviewed_transport(environment, self.source / "src")
        self.check_install_and_uninstall(environment, self.source)

    def test_wheel_keeps_only_installable_code_and_passes_strict_types(self) -> None:
        environment = self.root / "installed"
        dist = self.root / "dist"
        self.command(
            "uv",
            "--no-config",
            "build",
            "--out-dir",
            dist,
            cwd=self.source,
            environment=environment,
        )
        (wheel,) = dist.glob("*.whl")
        with ZipFile(wheel) as archive:
            members = set(archive.namelist())
            self.assertEqual(
                sorted(
                    name
                    for name in members
                    if name.endswith(".py") and not Path(name).name.startswith("_")
                ),
                [],
                "Move implementations into _modules and export public names from __init__.py",
            )
            self.assertEqual(
                {name for name in members if ".dist-info/" not in name},
                WHEEL_MEMBERS,
            )
            unpacked = self.root / "unpacked"
            archive.extractall(unpacked)
        # Import Linter resolves external packages only at the top level.
        # Allow urllib.parse for request matching while excluding network clients.
        self.command(
            Path(sys.executable).with_name("ruff"),
            "check",
            "--isolated",
            "--select",
            "TID251",
            "--config",
            'lint.flake8-tidy-imports.banned-api."urllib.request".msg = "Inject audit I/O"',
            unpacked / "k8s_infrastructure_qualification/registered_audit",
            cwd=self.caller,
            environment=environment,
        )
        self.command(
            Path(sys.executable).with_name("lint-imports"),
            "--no-cache",
            "--no-logo",
            self.source / "pyproject.toml",
            cwd=unpacked,
            environment=environment,
        )
        self.command(
            sys.executable,
            "-I",
            "-B",
            "-m",
            "mypy",
            "--config-file",
            self.source / "pyproject.toml",
            "--no-incremental",
            unpacked / "k8s_infrastructure_provider",
            unpacked / "k8s_infrastructure_qualification",
            cwd=self.caller,
            environment=environment,
        )
        self.command(
            "uv",
            "--no-config",
            "sync",
            "--locked",
            "--no-dev",
            "--no-install-project",
            cwd=self.source,
            environment=environment,
        )
        self.command(
            "uv",
            "--no-config",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--python",
            environment / "bin/python",
            wheel,
            cwd=self.caller,
            environment=environment,
        )
        stage_asset_cases(self.caller)
        with asset_http.environment(self.caller):
            self.command(
                environment / "bin/python",
                "-I",
                "-B",
                "-c",
                WHEEL_TRANSFER_PROBE,
                *sorted(
                    ".".join(Path(name).parent.parts)
                    for name in members
                    if name.endswith("/__init__.py")
                    and not any(part.startswith("_") for part in Path(name).parent.parts)
                ),
                cwd=self.caller,
                environment=environment,
            )
        self.command(
            "uv",
            "--no-config",
            "sync",
            "--locked",
            "--no-dev",
            "--extra",
            "tls",
            "--extra",
            "registered-declarations",
            "--extra",
            "host-admission",
            "--no-install-project",
            "--inexact",
            cwd=self.source,
            environment=environment,
        )
        (installed_root,) = environment.glob("lib/python*/site-packages")
        self.check_reviewed_transport(environment, installed_root)
        self.check_install_and_uninstall(environment, environment)
