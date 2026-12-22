"""Exercise active operator examples and their registered entry point."""

import json
import shlex
import subprocess
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest
from markdown_it import MarkdownIt

from harness.check_docs import ShellFenceRole, inline_code, runbook_fences
from src.k8s_infrastructure_provider.cli import main


def test_quickstart_and_inventory(capsys: pytest.CaptureFixture[str]) -> None:
    root = Path(__file__).resolve().parents[2]
    inventory = tomllib.loads((root / "harness/manifest.toml").read_text())["inventory"]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    installed = inventory["installed"]
    assert project["scripts"] == {name: data["entry"] for name, data in installed.items()}
    route = installed["k8s-infrastructure"]
    assert route["legacy"] == "scripts.iac_pilot"
    assert route["operations"] == [
        "preview",
        "disposable preview",
        "disposable preflight",
        "disposable stage",
    ]
    assert set(route["forwarded"]) == {
        "register",
        "bootstrap",
        "plan",
        "apply",
        "plan-destroy",
        "destroy",
        "verify",
    }
    assert (root / route["launcher"]).is_file()
    assert main([]) == 0
    help_text = capsys.readouterr().out
    commands = help_text.split("{", 1)[1].split("}", 1)[0].split(",")
    assert set(commands) == set(route["forwarded"]) | {op.split()[0] for op in route["operations"]}
    lines = [
        line
        for fence in runbook_fences("README.md", (root / "README.md").read_text())
        if fence.role == ShellFenceRole.OPERATION
        for line in fence.text.splitlines()
    ]
    assert (
        'UV_PROJECT_ENVIRONMENT="$PWD/.local/operator" uv sync --locked --no-dev --extra tls'
        in lines
    )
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


def test_disposable_readme_matches_help_and_previews(tmp_path: Path, capsys) -> None:
    text = (Path(__file__).resolve().parents[2] / "README.md").read_text()
    (example,) = [
        t.content for t in MarkdownIt().parse(text) if t.type == "fence" and t.info == "toml"
    ]
    with pytest.raises(SystemExit) as help_result:
        main(["disposable", "--help"])
    assert help_result.value.code == 0
    assert example in capsys.readouterr().out
    (invocation,) = [
        line for line in inline_code(text) if line.startswith("k8s-infrastructure disposable ")
    ]
    args = shlex.split(invocation)
    assert args == [
        "k8s-infrastructure",
        "disposable",
        "preview",
        "$HOME/sandbox-kind-state/selection.toml",
    ]
    selection = tmp_path / "selection.toml"
    selection.write_text(example)
    selection.chmod(0o600)
    assert main(["disposable", "preview", str(selection)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["cluster"] == "sandbox-local" and result["execution"] == "not-performed"
