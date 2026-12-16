"""Verify clean local installs through the provider and qualification APIs."""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
PROJECT_FILES = (".python-version", "pyproject.toml", "setup.py", "uv.lock", "README.md")
PROBE = """
import inspect
import json
import sys
from pathlib import Path

from k8s_infrastructure_provider import contains, fingerprint, reference
from k8s_infrastructure_qualification import assert_job_completed

job = json.loads(Path("job.json").read_text())
assert contains({"status": {"conditions": job["status"]["conditions"]}}, job)
assert reference(job) == ("Job", "probe", "test")
assert fingerprint({"kind": "PriorityClass", "value": 100, "description": "Build jobs"}) == (
    "ea7953a30f2d41356267cdfbe201e0159b04ef668c44b98b37a06af3cd3f45a6"
)
assert_job_completed(job)
for changes, expected in (
    ({"status": {}}, ValueError),
    ({"status": {"conditions": [42]}}, ValueError),
    ({"status": {"conditions": [{"type": "Complete"}]}}, ValueError),
    ({"status": {"conditions": []}}, AssertionError),
    ({"status": {"conditions": [{"type": "Failed", "status": "True"}]}}, AssertionError),
):
    try:
        assert_job_completed(job | changes)
    except expected:
        continue
    raise AssertionError(f"Expected {expected.__name__}")
origin = Path(sys.argv[1])
assert all(
    Path(inspect.getfile(function)).is_relative_to(origin)
    for function in (contains, fingerprint, reference, assert_job_completed)
)
assert "scripts" not in sys.modules and "harness" not in sys.modules
"""


class InstallablePackageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="infrastructure-package-")))
        self.source = self.root / "source"
        self.source.mkdir()
        for name in PROJECT_FILES:
            shutil.copyfile(ROOT / name, self.source / name)
        # Include competing packages so an overly broad discovery rule
        # can actually put forbidden modules into the inspected wheel.
        for directory in ("src", "scripts", "tests", "harness"):
            shutil.copytree(
                ROOT / directory,
                self.source / directory,
                ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"),
            )
        for directory in ("src/unrelated", "harness", "tests", "scripts"):
            candidate = self.source / directory
            candidate.mkdir(exist_ok=True)
            (candidate / "__init__.py").touch()
            (candidate / "excluded_probe.py").touch()
        self.caller = self.root / "caller"
        self.caller.mkdir()
        job = {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": "probe", "namespace": "test"},
            "status": {"conditions": [{"type": "Complete", "status": "True"}]},
        }
        (self.caller / "job.json").write_text(json.dumps(job), encoding="utf-8")

    def command(self, *args: str | Path, cwd: Path, environment: Path) -> None:
        env = os.environ | {
            "UV_OFFLINE": "1",
            "UV_PYTHON_DOWNLOADS": "never",
            "UV_PROJECT_ENVIRONMENT": str(environment),
            "UV_PYTHON": sys.executable,
        }
        result = subprocess.run(
            args, cwd=cwd, env=env, capture_output=True, encoding="utf-8", timeout=60, check=False
        )
        self.assertEqual(result.returncode, 0, f"{args}:\n{result.stdout}\n{result.stderr}")

    def check_install_and_uninstall(self, environment: Path, origin: Path) -> None:
        python = environment / "bin/python"
        self.command(
            python, "-I", "-B", "-c", PROBE, origin, cwd=self.caller, environment=environment
        )
        self.command(
            "uv",
            "--no-config",
            "pip",
            "uninstall",
            "--python",
            python,
            "k8s-infrastructure",
            cwd=self.caller,
            environment=environment,
        )
        self.command(
            python,
            "-I",
            "-B",
            "-c",
            "from importlib.util import find_spec; "
            "assert find_spec('k8s_infrastructure_provider') is None; "
            "assert find_spec('k8s_infrastructure_qualification') is None; "
            "assert find_spec('yaml') is not None",
            cwd=self.caller,
            environment=environment,
        )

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
                {name for name in members if ".dist-info/" not in name},
                {
                    "k8s_infrastructure_provider/__init__.py",
                    "k8s_infrastructure_provider/_objects/__init__.py",
                    "k8s_infrastructure_provider/py.typed",
                    "k8s_infrastructure_qualification/__init__.py",
                    "k8s_infrastructure_qualification/_jobs.py",
                    "k8s_infrastructure_qualification/py.typed",
                },
            )
            unpacked = self.root / "unpacked"
            archive.extractall(unpacked)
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
            "--strict",
            "--no-incremental",
            "--python-version",
            "3.12",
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
        self.check_install_and_uninstall(environment, environment)
