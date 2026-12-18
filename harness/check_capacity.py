"""Compare the operator tables with reviewed local kind capacity inputs."""

from difflib import unified_diff
from pathlib import Path

import yaml

from scripts.providers.local_kind.capacity.policy import envelope
from scripts.providers.local_kind.profile import PROFILES, load_profile

from .check_docs import table_rows

_GUIDE = Path("docs/node-capacity.md")
_DESIGN = Path("docs/capacity/fleetiq-full-installation.yaml")


def _whole_units(memory: int, unit: int) -> int:
    amount, remainder = divmod(memory, unit)
    if remainder:
        raise ValueError("Capacity table units would round the reviewed memory budget")
    return amount


def _cap(budget: dict[str, int]) -> str:
    return f"{budget['cpus']} / {_whole_units(budget['memoryBytes'], 1024**3)} GiB"


def _pods(budget: dict[str, int]) -> str:
    pods = envelope(budget)
    return f"{pods['cpuMillicores']}m / {_whole_units(pods['memoryBytes'], 1024**2)}Mi"


def check_capacity(root: Path) -> list[str]:
    """Report changed inputs or stale operator rows without touching historical evidence."""
    expected = [
        [
            "Profile",
            "Control-plane cap",
            "Control-plane Pods",
            "Worker cap",
            "Worker Pods",
            "Minimum engine",
        ]
    ]
    source = _DESIGN
    try:
        for name in PROFILES:
            source = Path("clusters/local-kind") / name / "profile.yaml"
            profile = load_profile(root / source, name=name)
            control = profile["nodes"]["control-plane"]
            worker = profile["nodes"]["worker"]
            expected.append(
                [
                    f"`{name}`",
                    _cap(control),
                    _pods(control),
                    _cap(worker),
                    _pods(worker),
                    _cap(profile["minimumEngine"]),
                ]
            )
        source = _DESIGN
        design = yaml.safe_load((root / source).read_text(encoding="utf-8"))
        host = design["hostPrerequisites"]
        expected.append(
            ["Profile", "Installed RAM", "Available RAM", "Free backing storage", "Idle window"]
        )
        expected.append(
            [
                f"`{design['profile']}`",
                f"{host['physicalMemoryGiB']} GiB",
                f"{host['availableMemoryGiB']} GiB",
                f"{host['availableDiskGiB']} GiB",
                "Required" if host["idleBenchmarkWindow"] else "Optional",
            ]
        )
        source = _GUIDE
        rows = table_rows(
            (root / source).read_text(encoding="utf-8"),
            heading="Reviewed profile budgets",
            include_headers=True,
        )
        actual = [[cell.content for cell in row] for row in rows]
    except (OSError, ValueError, yaml.YAMLError, KeyError, TypeError) as error:
        return [f"{source}: {error}"]
    if actual == expected:
        return []
    diff = unified_diff(
        [" | ".join(row) for row in actual],
        [" | ".join(row) for row in expected],
        fromfile=str(_GUIDE),
        tofile="reviewed profile budgets",
        lineterm="",
        n=0,
    )
    return ["\n".join(diff)]
