import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.fixtures.kind_just_declarations import SCHEMA, declaration_examples, invalid_declarations

from .inventory import FIXTURES

ROOT = Path(__file__).resolve().parents[3]
PROJECT_FILES = (".python-version", "pyproject.toml", "uv.lock", "README.md")


class InstallationCase(unittest.TestCase):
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
        self.caller.mkdir(mode=0o700)
        shutil.copyfile(SCHEMA, self.caller / "schema.json")
        examples = declaration_examples()
        cases = [("\ufeff " + json.dumps(value) + "\n", None) for value in examples.values()]
        (self.caller / "declarations.json").write_text(
            json.dumps([*cases, *invalid_declarations(examples)]), encoding="utf-8"
        )
        job = {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": "probe", "namespace": "test"},
            "status": {"conditions": [{"type": "Complete", "status": "True"}]},
        }
        shutil.copyfile(
            ROOT / "clusters/local-kind/isolated-network-local/database/releases.json",
            self.caller / "database.json",
        )
        shutil.copyfile(
            ROOT / "tests/fixtures/database-controllers.yaml", self.caller / "controllers.yaml"
        )
        for name in ("argo-argocd.yaml", "argo-workflows.yaml"):
            shutil.copyfile(ROOT / "tests/fixtures" / name, self.caller / name)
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
        # Run the real registration fixture with a competing install in its .venv.
        for cases in (
            (
                "tests.test_kind_just_declaration_preflight",
                "tests.test_kind_just_registry.InstalledRegistrationTests",
            ),
            ("tests.test_kind_just_create",),
            ("tests.test_kind_just_destroy",),
            ("tests.test_kind_just_bootstrap",),
        ):
            self.command(
                python,
                "-I",
                "-B",
                FIXTURES / "registration.py",
                ROOT,
                *cases,
                cwd=self.caller,
                environment=environment,
            )
        self.command(
            python,
            "-I",
            "-B",
            FIXTURES / "exports.py",
            origin,
            cwd=self.caller,
            environment=environment,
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
            FIXTURES / "uninstall.py",
            cwd=self.caller,
            environment=environment,
        )
