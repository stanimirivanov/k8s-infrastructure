"""Exercise the normal pytest entry point in a disposable checkout."""

import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from harness.tests.checkout import ROOT, commit, repository

pytestmark = pytest.mark.integration


def run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--disable-socket",
            "--unit-feedback",
            "-m",
            "not integration",
            "tests",
            *args,
        ],
        cwd=root,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=30,
        check=False,
    )


@pytest.fixture
def checkout(tmp_path: Path):
    with repository(tmp_path):
        for name in (
            "pyproject.toml",
            "uv.lock",
            "harness/__init__.py",
            "harness/check_docs.py",
            "harness/tests/__init__.py",
            "harness/tests/suite.py",
            "harness/tests/feedback.py",
        ):
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        (tmp_path / "tests").mkdir()
        shutil.copyfile(
            ROOT / "harness/tests/fixtures/unit_order.py", tmp_path / "tests/test_order.py"
        )
        commit(tmp_path)
        yield tmp_path


def test_reordered_pass_keeps_first_failure_and_excludes_skips(checkout: Path) -> None:
    failed = run(checkout)
    assert failed.returncode == 1, failed.stdout
    assert "1 failed, 1 passed, 1 skipped" in failed.stdout
    unavailable = checkout / "skip-reader"
    unavailable.touch()
    skipped = run(checkout)
    assert skipped.returncode == 0 and "2 skipped" in skipped.stdout
    unavailable.unlink()
    passed = run(checkout, "--unit-order-seed=1")
    assert passed.returncode == 0, passed.stdout
    assert "test_reader" in passed.stdout and "1 failed / 2 executed, 1 skipped" in passed.stdout
    assert "first failure run 1" in passed.stdout
    assert "comparable complete runs: 3" in passed.stdout
    assert "test_missing" not in passed.stdout


def test_slow_isolated_pass_is_advisory(checkout: Path) -> None:
    # Advance only the observer's clock, after the session has started.
    (checkout / "tests/conftest.py").write_text(
        "from harness.tests import feedback\n"
        "def pytest_sessionstart():\n"
        "    start = feedback.perf_counter()\n"
        "    feedback.perf_counter = lambda: start + 61\n"
    )
    result = run(checkout, "-k", "reader")
    assert result.returncode == 0, result.stdout
    assert "over 60s advisory" in result.stdout
    assert "1 passed" in result.stdout


def test_failed_make_stops_without_a_retry(checkout: Path) -> None:
    for package in ("provider", "qualification"):
        (checkout / f"src/k8s_infrastructure_{package}").mkdir(parents=True)
    shutil.copyfile(ROOT / "Makefile", checkout / "Makefile")
    result = subprocess.run(
        ["make", "test"],
        cwd=checkout,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=30,
        check=False,
        env=os.environ | {"UV_PROJECT_ENVIRONMENT": sys.prefix, "UV_OFFLINE": "1"},
    )
    assert result.returncode != 0
    assert "test_reader" in result.stdout and "--context=integration" not in result.stdout, (
        result.stdout
    )
    with closing(sqlite3.connect(checkout / ".local/unit-feedback/history.sqlite3")) as db:
        assert db.execute("SELECT exitcode FROM runs").fetchall() == [(1,)]
        assert db.execute("SELECT phase FROM results WHERE outcome='failed'").fetchall() == [
            ("call",)
        ]


def test_changed_selection_inputs_or_revision_cannot_supply_a_pass(checkout: Path) -> None:
    assert run(checkout).returncode == 1
    isolated = run(checkout, "-k", "reader")
    changed_seed = run(checkout, "--unit-order-seed=1", "--hypothesis-seed=500")
    source = checkout / "tests/test_order.py"
    original = source.read_bytes()
    source.write_bytes(original + b"\n")
    edited = run(checkout, "--unit-order-seed=1")
    source.write_bytes(original)
    (checkout / "README.md").write_text("new revision")
    commit(checkout)
    revised = run(checkout, "--unit-order-seed=1")
    for result in (isolated, changed_seed, edited, revised):
        assert result.returncode == 0, result.stdout
        assert "comparable complete runs: 1" in result.stdout
        assert "first failure" not in result.stdout


def test_unit_feedback_refuses_socket_override(checkout: Path) -> None:
    result = run(checkout, "--force-enable-socket")
    assert result.returncode == 4, result.stdout
    assert "--disable-socket" in result.stdout
