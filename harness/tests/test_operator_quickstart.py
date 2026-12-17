"""Exercise active operator examples and their registered entry point."""

import shlex
import subprocess
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest
from markdown_it import MarkdownIt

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
    examples = []
    for token in MarkdownIt().parse((root / "README.md").read_text()):
        if token.type == "fence" and token.info == "sh":
            for line in token.content.splitlines():
                if line.startswith(".venv/bin/k8s-infrastructure"):
                    examples.append(shlex.split(line)[1:])
    assert [] in examples and ["--help"] in examples and ["preview", "--help"] in examples
    assert ["preview", "plan-create", "--profile", "retained-434"] in examples
    with patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected tool")):
        for args in examples:
            if "--help" in args:
                with pytest.raises(SystemExit) as exc:
                    main(args)
                assert exc.value.code == 0
            else:
                assert main(args) == 0
            assert not capsys.readouterr().err
