"""Exercise the same offline rehearsal through both public routes."""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import iac_pilot
from src.k8s_infrastructure_provider.cli import main


def test_discovery_only(capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected tool")):
        assert main([]) == 0
    output = capsys.readouterr().out
    for term in ("Base", "Registered", "Retained", "Consumer", "preview", "just --list kind"):
        assert term in output


@pytest.mark.parametrize("profile", ["pilot", "retained-434"])
@pytest.mark.parametrize("action", iac_pilot.ACTIONS)
def test_offline_parity(action: str, profile: str, capsys: pytest.CaptureFixture[str]) -> None:
    args = [action, "--profile", profile]
    with patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected tool")):
        status = iac_pilot.main(args)
        expected = capsys.readouterr()
        assert main(["preview", *args]) == status
        assert capsys.readouterr() == expected


@pytest.mark.parametrize(
    "args",
    [
        ["plan"],
        ["preview"],
        ["preview", "observ"],
        ["preview", "observe", "--profiel", "pilot"],
        ["preview", "observe", "--profile"],
        ["preview", "observe", "--execute"],
        ["preview", "observe", "--exec"],
        ["preview", "observe", "--profile", "unknown"],
    ],
)
def test_bad_arguments_refused(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with (
        patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected tool")),
        pytest.raises(SystemExit) as exc,
    ):
        main(args)
    assert exc.value.code == 2
    assert "error:" in capsys.readouterr().err


@pytest.mark.integration
class ArchivePreviewTests(unittest.TestCase):
    def test_preview_runs_without_the_harness_or_installation(self) -> None:
        for module in ("src.k8s_infrastructure_provider", "scripts.iac_pilot"):
            args = ["preview"] if module.startswith("src.") else []
            result = subprocess.run(
                [sys.executable, "-E", "-s", "-B", "-m", module, *args, "observe"],
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, b"")
            self.assertEqual(
                result.stdout,
                b"Offline preview observe on perfeng-iac-pilot-74 using the laptop's default Docker daemon.\n",
            )
