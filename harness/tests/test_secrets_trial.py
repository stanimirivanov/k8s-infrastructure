"""Check the synthetic trial's public outcomes without installing scanners."""

import json
import sys
from pathlib import Path

import pytest

from harness.tests.secrets_trial import Observation, observe, snapshot

BASELINE = {"version": "1.5.0", "plugins_used": [{"name": "KeywordDetector"}], "results": {}}


def _child(code: str, tool: str = "gitleaks") -> Observation:
    return observe(
        Path.cwd(),
        [sys.executable, "-c", "import sys;" + code],
        tool,
        {"synthetic-sentinel"},
        timeout=1,
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("tool", "report"), [("gitleaks", "[]"), ("detect-secrets", json.dumps(BASELINE))]
)
def test_only_valid_consistent_reports_can_be_clean(tool: str, report: str) -> None:
    assert _child(f"print({report!r})", tool).status == "clean"
    for code in (
        "print('null')",
        "print('{')",
        "print('{}')",
        "print('[{}]')",
        f"print({report!r});sys.exit(3)",
        f"print({report!r});print('error',file=sys.stderr)",
    ):
        assert _child(code, tool).status == "incomplete"


@pytest.mark.integration
def test_exit_zero_does_not_override_findings(tmp_path: Path) -> None:
    (tmp_path / "example").touch()
    hit = {"filename": "example", "line_number": 1, "type": "Keyword", "hashed_secret": "opaque"}
    report = json.dumps(BASELINE | {"results": {"example": [hit]}})
    result = observe(
        tmp_path, [sys.executable, "-c", f"print({report!r})"], "detect-secrets", set()
    )
    assert result == Observation("detected", (("example", 1, "Keyword"),))


@pytest.mark.integration
def test_scanner_errors_never_relay_output(capfd: pytest.CaptureFixture[str]) -> None:
    for source in ("sys.stdout", "sys.stderr"):
        assert (
            _child(f"print('synthetic-sentinel', file={source})").status == "incomplete-disclosure"
        )
    for code in ("sys.exit(2)", "import time;time.sleep(10)", "print('x'*70000)"):
        assert _child(code).status == "incomplete"
    assert capfd.readouterr() == ("", "")


@pytest.mark.integration
def test_absent_and_non_repository_inputs_are_incomplete(tmp_path: Path) -> None:
    for repo in (tmp_path / "missing", tmp_path):
        assert snapshot(repo, tmp_path / "out", {}) == "incomplete"
    assert observe(tmp_path, [str(tmp_path / "missing")], "gitleaks", set()).status == "incomplete"


@pytest.mark.integration
def test_bad_plugin_metadata_or_duplicate_results_cannot_hide_findings() -> None:
    for report in (
        '{"version":"1.5.0","plugins_used":true,"results":{}}',
        '{"version":"1.5.0","plugins_used":[{"name":"KeywordDetector"}],"results":{"bad":1},"results":{}}',
    ):
        assert _child(f"print({report!r})", "detect-secrets").status == "incomplete"
