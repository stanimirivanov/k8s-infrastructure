"""Make omissions in the installed replay matrix visible before building a wheel."""

from pathlib import Path

import pytest

from harness.tests.installation.replays import reviewed_programs


def test_replay_inventory_requires_registered_siblings(tmp_path: Path) -> None:
    programs = reviewed_programs()
    assert len(programs["transition"]) == 2
    for name in programs:
        (tmp_path / f"{name}.py").touch()
    (tmp_path / "__init__.py").touch()
    assert reviewed_programs(tmp_path) == programs
    additional = tmp_path / "new_capability.py"
    additional.touch()
    with pytest.raises(AssertionError, match="new_capability"):
        reviewed_programs(tmp_path)
    additional.unlink()
    (tmp_path / "network.py").unlink()
    with pytest.raises(AssertionError, match="network"):
        reviewed_programs(tmp_path)
