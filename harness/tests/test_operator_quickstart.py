"""Exercise active operator examples and their registered entry point."""

import shlex
import subprocess
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

from harness.check_docs import ShellFenceRole, runbook_fences
from src.k8s_infrastructure_provider.cli import main


def test_quickstart_and_inventory(capsys: pytest.CaptureFixture[str]) -> None:
    root = Path(__file__).resolve().parents[2]
    inventory = tomllib.loads((root / "harness/manifest.toml").read_text())["inventory"]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    installed = inventory["installed"]
    assert project["scripts"] == {name: data["entry"] for name, data in installed.items()}
    route = installed["k8s-infrastructure"]
    assert route["legacy"] == "scripts.iac_pilot"
    assert route["operations"] == ["preview"]
    lines = [
        line
        for fence in runbook_fences("README.md", (root / "README.md").read_text())
        if fence.role == ShellFenceRole.OPERATION
        for line in fence.text.splitlines()
    ]
    assert 'UV_PROJECT_ENVIRONMENT="$PWD/.local/operator" uv sync --locked --no-dev' in lines
    examples = [
        shlex.split(line)[1:]
        for line in lines
        if line.startswith(".local/operator/bin/k8s-infrastructure")
    ]
    assert examples == [
        [],
        ["--help"],
        ["preview", "--help"],
        ["preview", "preflight"],
        ["preview", "plan-create", "--profile", "retained-434"],
    ]
    with patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected tool")):
        for args in examples:
            assert not args or args[0] in ("--help", "preview")
            if "--help" in args:
                with pytest.raises(SystemExit) as exc:
                    main(args)
                assert exc.value.code == 0
            else:
                assert main(args) == 0
            assert not capsys.readouterr().err
