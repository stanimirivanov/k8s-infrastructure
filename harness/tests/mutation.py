"""Opt-in mutation replay. Invoke this file explicitly with pytest."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from harness.native import run_tool, write_diagnostics

ROOT = Path(__file__).resolve().parents[2]


def check_score(report: dict[str, int]) -> None:
    """Count every generated mutant, including untested and failed cases."""
    killed, survived = report["killed"], report["survived"]
    untested = report["no_tests"] + report["skipped"]
    failed = sum(
        report[key]
        for key in ("timeout", "segfault", "suspicious", "check_was_interrupted_by_user")
    )
    total = report["total"]
    print(f"killed={killed}/{total} survived={survived} untested={untested} failed={failed}")
    if any(type(n) is not int or n < 0 for n in report.values()):
        raise ValueError("Invalid mutation counts")
    if not total or killed + survived + untested + failed != total or failed:
        raise ValueError("Empty, incomplete or failed mutation run")
    if killed * 10 < total * 9:
        raise ValueError("Mutation score below 90%")


@pytest.mark.integration
def test_public_behavior(tmp_path: Path) -> None:
    """Keep generated source, test caches and reports outside the checkout."""
    for name in (".python-version", "pyproject.toml", "uv.lock"):
        shutil.copyfile(ROOT / name, tmp_path / name)
    shutil.copytree(ROOT / "src", tmp_path / "src", ignore=shutil.ignore_patterns("__pycache__"))
    cases = Path("tests/mutation_cases.py")
    (tmp_path / "tests").mkdir()
    shutil.copyfile(ROOT / "harness/mutation_cases.py", tmp_path / cases)
    print(f"Mutation replay directory: {tmp_path}")
    for args in (["run", "--max-children", "2"], ["export-cicd-stats"], ["results"]):
        result = run_tool(
            [sys.executable, "-I", "-m", "mutmut", *args],
            tmp_path,
            env={"PATH": os.defpath, "HOME": str(tmp_path), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
            timeout=90,
        )
        if result.returncode or args == ["results"]:
            write_diagnostics(result.stdout, sys.stdout)
            write_diagnostics(result.stderr, sys.stderr)
        result.check_returncode()
    check_score(json.loads((tmp_path / "mutants/mutmut-cicd-stats.json").read_bytes()))


@pytest.mark.integration
@pytest.mark.parametrize(
    ("case", "module", "guard", "replacement"),
    [
        (
            "wrong_owner",
            "_registry",
            '\n        or row["target"] != target',
            "",
        ),
        ("blank_approver", "_plans", "name.strip() and not re.search", "name and not re.search"),
        ("noncanonical_time", "_plans", '.isoformat() + "Z" == time', ".isoformat()"),
        ("blank_receipt", "_files", "if not data.strip():", "if not data:"),
        ("shared_receipt", "_files", "metadata.st_nlink != 1", "False"),
        ("wrong_plan", "_plans", 'file == str(folder / "saved.tfplan")', "True"),
    ],
)
def test_registered_guard(
    tmp_path: Path, case: str, module: str, guard: str, replacement: str
) -> None:
    """Require the named public regression to pass before and fail after one guard changes."""
    package = Path("src/k8s_infrastructure_provider")
    shutil.copytree(
        ROOT / package, tmp_path / package, ignore=shutil.ignore_patterns("__pycache__")
    )
    suite = "test_registered_refusals.py"
    shutil.copyfile(ROOT / "tests" / suite, tmp_path / suite)
    source = tmp_path / package / "registered" / f"{module}.py"
    original = source.read_text()
    assert original.count(guard) == 1, f"Review mutation site for {case}"
    node = f"{suite}::test_{case}"
    for mutated in (False, True):
        if mutated:
            source.write_text(original.replace(guard, replacement))
        result = run_tool(
            [
                sys.executable,
                "-IB",
                "-m",
                "pytest",
                "-o",
                "pythonpath=.",
                "-p",
                "pytest_socket",
                "--disable-socket",
                "--tb=short",
                "-q",
                node,
            ],
            tmp_path,
            env={"PATH": os.defpath, "HOME": str(tmp_path), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
            timeout=30,
        )
        if mutated:
            assert (
                result.returncode == pytest.ExitCode.TESTS_FAILED
                and f"FAILED {node}".encode() in result.stdout
                and (
                    b"Regex pattern did not match" in result.stdout
                    or b"DID NOT RAISE" in result.stdout
                )
                and b"1 failed in " in result.stdout
            ), result
        else:
            result.check_returncode()
            assert b"1 passed" in result.stdout, result
