"""Reviewed capability programs for the competing-installation checks."""

from pathlib import Path

from . import (
    admission,
    argo_cd,
    audit,
    bounded,
    capacity,
    cold,
    configuration,
    database,
    delegated,
    isolated,
    metrics,
    network,
    pilot,
    storage,
    transition,
    workflows,
)

CAPABILITIES = (
    delegated,
    transition,
    capacity,
    configuration,
    database,
    network,
    isolated,
    bounded,
    cold,
    storage,
    audit,
    admission,
    workflows,
    metrics,
    argo_cd,
    pilot,
)


def reviewed_programs(directory: Path = Path(__file__).parent) -> dict[str, tuple[str, ...]]:
    programs: dict[str, tuple[str, ...]] = {
        module.__name__.split(".")[-1]: module.PROGRAMS for module in CAPABILITIES
    }
    files = {path.stem for path in directory.glob("*.py")} - {"__init__"}
    if files != programs.keys():
        raise AssertionError(f"Replay inventory mismatch: {sorted(files ^ programs.keys())}")
    for name, cases in programs.items():
        if not cases or not all(case.strip() for case in cases):
            raise AssertionError(f"Empty capability replay: {name}")
    return programs
