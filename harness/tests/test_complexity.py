"""Measure incremental limits using real native diagnostics and disposable Git history."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from harness.complexity import regressions
from harness.tests.checkout import commit, repository

pytestmark = pytest.mark.integration


@pytest.fixture
def checkout(tmp_path: Path) -> Iterator[Path]:
    with repository(tmp_path):
        (tmp_path / "tests").mkdir()
        (tmp_path / "harness/tests/fixtures").mkdir(parents=True)
        (tmp_path / "tests/helper.py").write_text("def existing():\n" + "    pass\n" * 32)
        commit(tmp_path)
        yield tmp_path


@pytest.mark.parametrize(
    ("code", "body", "step"),
    [
        ("C901", "    if x: pass\n" * 8, "    if x: pass\n"),
        ("PLR0915", "    x += 1\n" * 29, "    x += 1\n"),
        (
            "CCR001",
            "".join("    " * i + "if x:\n" for i in range(1, 5))
            + "    " * 5
            + "pass\n"
            + "    if x:\n        if x: pass\n    if x: pass\n",
            "    if x: pass\n",
        ),
    ],
)
def test_new_fixture_rejects_only_excess_complexity(
    checkout: Path, code: str, body: str, step: str
) -> None:
    path = checkout / "harness/tests/fixtures/replay.py"
    cases = "CASES = (\n" + "".join(f"    {i},\n" for i in range(1200)) + ")\n"
    source = cases + "async def replay(x):  # noqa\n" + body
    for extra in ("", step):
        path.write_text(source + extra)
        assert regressions(checkout) == []
    path.write_text(source + step * 2)
    (finding,) = regressions(checkout)
    assert code in finding and "replay.py" in finding and "replay" in finding


def test_reductions_become_the_next_limit_and_disappear_when_resolved(checkout: Path) -> None:
    path = checkout / "tests/helper.py"

    def change(n: int):
        path.write_text("# offset\ndef existing():\n" + "    pass\n" * n)
        return regressions(checkout)

    assert change(32) == []
    assert change(31) == []
    commit(checkout)
    assert "32 > 31" in change(32)[0]
    assert change(30) == []
    commit(checkout)
    assert "31 > 30" in change(31)[0]


def test_renamed_or_nested_functions_cannot_borrow_old_scores(checkout: Path) -> None:
    path = checkout / "tests/helper.py"
    path.write_text("class Other:\n    def existing(self):\n" + "        pass\n" * 32)
    (finding,) = regressions(checkout)
    assert "Other.existing" in finding and "32 > 30" in finding


def test_duplicate_names_cannot_hide_new_excess(checkout: Path) -> None:
    path = checkout / "tests/helper.py"
    path.write_text(path.read_text() + "\ndef existing():\n" + "    pass\n" * 31)
    (finding,) = regressions(checkout)
    assert "existing[2]" in finding and "31 > 30" in finding


def test_new_harness_module_has_no_legacy_allowance(checkout: Path) -> None:
    path = checkout / "harness/check.py"
    path.write_text("def check():\n" + "    pass\n" * 31)
    (finding,) = regressions(checkout)
    assert "harness/check.py" in finding and "31 > 30" in finding
