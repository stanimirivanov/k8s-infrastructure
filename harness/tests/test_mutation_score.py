"""Check the optional mutation threshold without installing mutmut."""

import tomllib
from pathlib import Path

import pytest

from harness.tests.mutation import check_score

REPORT = {
    "killed": 9,
    "survived": 1,
    "no_tests": 0,
    "skipped": 0,
    "suspicious": 0,
    "timeout": 0,
    "check_was_interrupted_by_user": 0,
    "segfault": 0,
    "total": 10,
}


def test_exact_threshold_passes() -> None:
    check_score(REPORT)


@pytest.mark.parametrize(
    "changes",
    [
        {"total": 0, "killed": 0, "survived": 0},
        {"total": 1, "killed": 0},
        {"total": 11, "no_tests": 1},
        {"total": 11, "skipped": 1},
        {"survived": 0, "timeout": 1},
        {"survived": 0},
        {"survived": -1, "killed": 11},
    ],
)
def test_empty_low_failed_or_inconsistent_report_is_rejected(changes: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        check_score(REPORT | changes)


def test_only_reviewed_private_modules_are_mutated() -> None:
    root = Path(__file__).resolve().parents[2]
    config = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["mutmut"]
    paths = config["only_mutate"]
    assert set(paths) == {
        "src/k8s_infrastructure_provider/_objects.py",
        "src/k8s_infrastructure_qualification/_jobs.py",
    }
    assert all((root / path).is_file() for path in paths)
