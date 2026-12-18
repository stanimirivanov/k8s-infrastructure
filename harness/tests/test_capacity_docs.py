"""Exercise the offline capacity comparison on disposable copies of reviewed inputs."""

from pathlib import Path
from shutil import copyfile

import pytest

from harness.check_capacity import check_capacity
from scripts.providers.local_kind.profile import PROFILES

ROOT = Path(__file__).resolve().parents[2]
GUIDE = "docs/node-capacity.md"
FULL = "clusters/local-kind/isolated-network-full-local/profile.yaml"


def test_current_capacity_tables_match_reviewed_profiles() -> None:
    errors = check_capacity(ROOT)
    assert not errors, "\n".join(errors)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    for source in (
        GUIDE,
        "docs/capacity/fleetiq-full-installation.yaml",
        *(f"clusters/local-kind/{name}/profile.yaml" for name in PROFILES),
    ):
        target = tmp_path / source
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(ROOT / source, target)
    return tmp_path


@pytest.mark.parametrize(
    ("source", "before", "after"),
    [
        (FULL, "memoryBytes: 6442450944", "memoryBytes: 6442450945"),
        (FULL, "cpus: 8", "cpus: 7"),
        (GUIDE, "3750m / 5532Mi", "3750m / 5533Mi"),
        (GUIDE, "3750m / 13724Mi", "3750m / 13723Mi"),
        (GUIDE, "30 GiB", "29 GiB"),
        (GUIDE, "Worker cap", "Worker allocatable"),
    ],
)
def test_capacity_drift_is_reported_without_rewriting(
    checkout: Path, source: str, before: str, after: str
) -> None:
    path = checkout / source
    original = path.read_text()
    assert before in original
    changed = original.replace(before, after, 1)
    path.write_text(changed)
    assert any(source in error for error in check_capacity(checkout))
    assert path.read_text() == changed


def test_historical_values_are_outside_current_budgets(checkout: Path) -> None:
    adr = Path("docs/decisions/0008-capped-kind-node-allocatable.md")
    (checkout / adr).parent.mkdir()
    copyfile(ROOT / adr, checkout / adr)
    guide = checkout / GUIDE
    guide.write_text(guide.read_text().replace("16155204Ki", "16155205Ki"))
    assert check_capacity(checkout) == []
    assert (checkout / adr).read_bytes() == (ROOT / adr).read_bytes()
