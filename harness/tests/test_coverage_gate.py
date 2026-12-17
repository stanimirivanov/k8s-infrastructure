"""Check the package coverage boundary and real child process tracing."""

import subprocess
import sys

import pytest


@pytest.mark.integration
def test_child_checks_a_saved_job() -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
from coverage import Coverage
from src.k8s_infrastructure_qualification import assert_job_completed
if tracer := Coverage.current():
    tracer.switch_context("job-child")
assert_job_completed({"kind": "Job", "apiVersion": "batch/v1", "status": {
    "conditions": [{"type": "Complete", "status": "True"}]}})
""",
        ],
        check=True,
        timeout=15,
    )


def report() -> dict:
    def file() -> dict:
        return {
            "summary": {
                "num_statements": 100,
                "covered_lines": 90,
                "num_branches": 10,
                "covered_branches": 9,
            },
            "contexts": {"1": ["unit", "integration", "integration|job-child"]},
            "excluded_lines": [],
        }

    return {
        "meta": {"branch_coverage": True},
        "files": {
            "src/k8s_infrastructure_provider/__init__.py": file(),
            "src/k8s_infrastructure_qualification/__init__.py": file(),
        },
    }


@pytest.mark.parametrize("metric", ["covered_lines", "covered_branches"])
def test_one_ratio_cannot_compensate_for_the_other(metric: str) -> None:
    from harness.coverage_gate import check_report

    data = report()
    inventory = set(data["files"])
    check_report(data, inventory)
    summary = next(iter(data["files"].values()))["summary"]
    summary.update(covered_lines=100, covered_branches=10)
    summary[metric] = 89 if metric == "covered_lines" else 8
    with pytest.raises(ValueError, match=metric):
        check_report(data, inventory)


@pytest.mark.parametrize("damage", ["package", "module", "branch", "child", "excluded", "empty"])
def test_incomplete_measurement_fails_closed(damage: str) -> None:
    from harness.coverage_gate import check_report

    data = report()
    files = data["files"]
    inventory = set(files)
    provider, qualification = files.values()
    match damage:
        case "package":
            files.popitem()
        case "module":
            inventory.add("src/k8s_infrastructure_provider/_missing.py")
        case "branch":
            data["meta"]["branch_coverage"] = False
        case "child":
            qualification["contexts"] = {"1": ["unit", "integration"]}
        case "excluded":
            provider["excluded_lines"] = [3]
        case "empty":
            qualification["summary"]["num_branches"] = 0
    with pytest.raises(ValueError):
        check_report(data, inventory)
