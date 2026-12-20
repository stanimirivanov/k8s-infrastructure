"""A deliberately order-dependent suite copied into a disposable pytest checkout."""

from pathlib import Path

import pytest

state = []


def test_writer():
    state.append(1)


def test_reader():
    if Path("skip-reader").exists():
        pytest.skip("input unavailable")
    assert not state


@pytest.mark.skip(reason="unavailable")
def test_missing():
    pass
