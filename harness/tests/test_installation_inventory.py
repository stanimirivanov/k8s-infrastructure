"""Verify the installation gate rejects changes to its reviewed fixture inventory."""

from pathlib import Path

import pytest

from harness.tests.installation.inventory import reviewed_programs


@pytest.mark.parametrize("change", ["unregistered", "missing", "empty"])
def test_replay_inventory_rejects_incomplete_coverage(tmp_path: Path, change: str) -> None:
    for program in reviewed_programs():
        (tmp_path / program.name).write_text("assert True\n")
    network = tmp_path / "network.py"
    if change == "missing":
        network.unlink()
    elif change == "empty":
        network.write_text("   \n")
    else:
        network = tmp_path / "new_capability.py"
        network.touch()
    with pytest.raises(AssertionError, match=network.name):
        reviewed_programs(tmp_path)
