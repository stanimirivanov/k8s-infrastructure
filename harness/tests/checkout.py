"""Disposable Git checkouts for offline harness comparisons."""

import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_FILES = (
    ".python-version",
    "clusters/local-kind/iac-pilot/main.tf",
    "clusters/local-kind/iac-pilot/.terraform.lock.hcl",
    "clusters/local-kind/iac-pilot/just-linux-amd64.sha256",
    "clusters/local-kind/minimal-demo/profile.yaml",
    "harness/doctor.py",
    "harness/toolchain.py",
    "harness/references.py",
    ".github/actions/setup-pinned-opentofu/action.yml",
    ".github/ISSUE_TEMPLATE/work-item.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/workflows/drift.yml",
    ".github/workflows/kind-plan.yml",
    ".github/workflows/kind-rehearsal.yml",
    ".github/workflows/pr-metadata.yml",
    ".github/workflows/tenant-b-controls.yml",
    ".github/workflows/validate.yml",
    ".gitignore",
    "Makefile",
    "harness/__init__.py",
    "harness/__main__.py",
    "harness/check_docs.py",
    "harness/checks.py",
    "harness/cluster_tree.py",
    "harness/hosted_fixtures.py",
    "harness/locked_export.py",
    "harness/manifest.py",
    "harness/manifest.toml",
    "harness/native.py",
    "harness/repository_policy.py",
    "harness/sprawl.py",
    "harness/action_pins.py",
    "harness/adapters.py",
    "harness/adapter_history.py",
    "harness/callers.py",
    "harness/tests/__init__.py",
    "harness/tests/test_check_docs.py",
    "harness/tests/test_repository_policy.py",
    "justfile",
    "pyproject.toml",
    "scripts/check_docs.py",
    "scripts/repository_policy.py",
)
FIXTURE_DOCUMENTS = {
    "docs/README.md": "# Documentation\n",
    "docs/decisions/README.md": "# Decisions\n",
    "docs/development/dependency-policy.md": "# Dependencies\n",
    "docs/development/harness.md": (
        "# Harness\n\n## TL;DR\n\n## Manual stages\n\n## Check contracts\n\n"
        "## PR quality verification\n\n## Supply chain verification\n\n"
        "## Release asset verification\n\n"
        "## Provider independence\n\n## Extending the harness\n"
    ),
    "docs/development/registered-kind-lifecycle.md": "# Registered kind\n\n## Run the offline gate\n",
    "harness/README.md": (
        "# Checks\n\n## TL;DR\n\n## Repair Markdown links\n\n"
        "## Repair repository policy violations\n\n"
        "## Repair script-sprawl violations\n\n## Repair manual stage failures\n\n"
        "## Repair PR quality failures\n\n## Repair supply chain failures\n\n"
        "## Repair release asset failures\n\n"
        "## Repair provider independence failures\n\n"
        "## Repair registered kind plan failures\n"
    ),
    "uv.lock": "",
}


@contextmanager
def repository(root: Path) -> Iterator[None]:
    """Isolate the caller's index, worktree, hooks and comparison revision."""
    with patch.dict(environ):
        for key in tuple(environ):
            if key.startswith("GIT_"):
                del environ[key]
        environ.update(REFACTOR_BASE="HEAD", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
        subprocess.run(["git", "init", "--quiet", str(root)], timeout=5, check=True)
        yield


def commit(root: Path) -> None:
    for args in (["add", "."], ["commit", "--quiet", "-m", "baseline"]):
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
                "core.hooksPath=/dev/null",
                *args,
            ],
            cwd=root,
            check=True,
            timeout=5,
        )


class HarnessCheckout(TestCase):
    def setUp(self) -> None:
        self.checkout = Path(self.enterContext(TemporaryDirectory())) / "checkout"
        self.enterContext(repository(self.checkout))
        # Copy explicit fixtures so the suite also works from a source
        # archive and never picks up unrelated checkout files.
        for name in FIXTURE_FILES:
            path = self.checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, path)
        for name, source in FIXTURE_DOCUMENTS.items():
            path = self.checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        self.commit_fixture()

    def commit_fixture(self) -> None:
        commit(self.checkout)

    def harness(
        self, *arguments: str, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "harness", *arguments],
            cwd=self.checkout,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
