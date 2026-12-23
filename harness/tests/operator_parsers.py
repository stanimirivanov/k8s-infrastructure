"""Capture operator parsers without invoking their operations."""

import argparse
import sys
import tomllib
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

import pytest

INVENTORY = tomllib.loads((Path(__file__).parents[1] / "manifest.toml").read_text())["inventory"]
MODULES = {
    path.removesuffix(".py").replace("/", ".")
    for path, role in INVENTORY["python"].items()
    if role == "operational" and path.startswith("scripts/")
}


def parser_for(module: str) -> argparse.ArgumentParser:
    """Capture the real parser with a fixed help request, never passing docs to main."""
    assert module in MODULES or module == "harness"
    entry = import_module("harness.__main__" if module == "harness" else module).main
    with patch.object(
        argparse.ArgumentParser, "parse_args", autospec=True, side_effect=SystemExit(0)
    ) as parse:
        with pytest.raises(SystemExit):
            if module == "harness":
                with patch.object(sys, "argv", ["harness", "--help"]):
                    entry()
            else:
                entry(["--help"])
    return parse.call_args.args[0]
