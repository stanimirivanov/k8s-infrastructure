"""Enforce independent statement and branch floors on the two maintained packages."""

import json
import sys
from pathlib import Path

PACKAGES = ("k8s_infrastructure_provider", "k8s_infrastructure_qualification")
REPORT = Path(".local/coverage/report.json")


def check_report(report: dict, inventory: set[str]) -> None:
    """Check the exact source inventory and unrounded counts, never the combined score."""
    files = report["files"]
    if not report["meta"]["branch_coverage"]:
        raise ValueError("Missing branch instrumentation")
    if set(files) != inventory:
        raise ValueError(f"Coverage source inventory differs: {sorted(set(files) ^ inventory)}")
    if any(entry["excluded_lines"] for entry in files.values()):
        raise ValueError("Excluded package lines are not allowed")

    for package in PACKAGES:
        entries = [entry for name, entry in files.items() if name.startswith(f"src/{package}/")]
        contexts = {
            label for entry in entries for labels in entry["contexts"].values() for label in labels
        }
        if not {"unit", "integration"} <= contexts:
            raise ValueError(f"{package}: missing unit or integration measurement")
        if (
            package == "k8s_infrastructure_qualification"
            and "integration|job-child" not in contexts
        ):
            raise ValueError("Missing subprocess coverage for the Job assertion")
        for covered, total in (
            ("covered_lines", "num_statements"),
            ("covered_branches", "num_branches"),
        ):
            hits = sum(entry["summary"][covered] for entry in entries)
            count = sum(entry["summary"][total] for entry in entries)
            if not 0 <= hits <= count or not count:
                raise ValueError(f"{package}: invalid {covered} counts")
            print(f"{package} {covered} {hits}/{count} ({hits / count:.2%})")
            if hits * 10 < count * 9:
                raise ValueError(f"{package}: {covered} below 90%")


if __name__ == "__main__":
    inventory = {
        path.as_posix() for package in PACKAGES for path in (Path("src") / package).rglob("*.py")
    }
    try:
        check_report(json.loads(REPORT.read_bytes()), inventory)
    except (OSError, KeyError, TypeError, ValueError) as error:
        sys.exit(f"Package coverage failed: {error}")
