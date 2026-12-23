"""Parse reviewed command arguments without executing shell text or live dispatch."""

import argparse
import json
import shlex
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from copy import deepcopy
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

import pytest

from harness.check_docs import ShellFenceRole, inline_code, runbook_fences, table_rows
from src.k8s_infrastructure_provider.cli import main

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = tomllib.loads((ROOT / "harness/manifest.toml").read_text())
INVENTORY = MANIFEST["inventory"]
MODULES = {
    path.removesuffix(".py").replace("/", ".")
    for path, role in INVENTORY["python"].items()
    if role == "operational" and path.startswith("scripts/")
}


def commands() -> Iterator[tuple[str, list[str]]]:
    """Read only simple runbook invocations. Keep substitutions as literal data."""
    for name in INVENTORY["runbook"]:
        arrays = {"$phase": ["network"]}
        for fence in runbook_fences(name, (ROOT / name).read_text()):
            if fence.role != ShellFenceRole.OPERATION:
                continue
            text = fence.text.replace("\\\n", " ")
            for key in ("capacity_target", "sandbox"):
                _, found, tail = text.partition(f"{key}=(\n")
                if found:
                    arrays["${" + key + "[@]}"] = shlex.split(tail.split("\n)", 1)[0])
            for line in text.splitlines():
                line = line.strip()
                if (
                    "-m scripts." not in line
                    and "-m harness " not in line
                    and not line.startswith(("just ", 'bash "$REGISTERED_KIND"'))
                ):
                    continue
                words = shlex.split(line, comments=True)
                if ">" in words:
                    assert words[-2] == ">"
                    words = words[:-2]
                args = [value for word in words for value in arrays.get(word, [word])]
                yield f"{name}:{fence.start_line}", args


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


def check_spelling(parser: argparse.ArgumentParser, args: list[str]) -> None:
    """Keep the documentation rule independent of production parser settings."""
    strict = deepcopy(parser)
    strict.allow_abbrev = False
    strict.parse_args(args)


@pytest.mark.parametrize("module", sorted(MODULES))
def test_operator_help(module: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as result:
        import_module(module).main(["--help"])
    assert result.value.code == 0
    assert "usage:" in capsys.readouterr().out


def test_stale_flag_is_refused() -> None:
    with pytest.raises(SystemExit) as error:
        parser_for("scripts.local_kind").parse_args(["health", "--stale"])
    assert error.value.code == 2


def test_provider_commands() -> None:
    seen = set()
    count = 0
    for where, words in commands():
        if "-m" not in words:
            continue
        index = words.index("-m")
        module = words[index + 1]
        args = words[index + 2 :]
        parser = parser_for(module)
        try:
            parsed = parser.parse_args(args)
            check_spelling(parser, args)
        except SystemExit as error:
            pytest.fail(f"{where}: {module} {args} exited {error.code}")
        if module == "harness":
            if parsed.command in ("check", "explain"):
                assert parsed.check in MANIFEST["checks"], where
            continue
        assert words[:index] in (
            ["uv", "run", "--locked", "python"],
            ["uv", "run", "--locked", "--offline", "python"],
            ["uv", "run", "--locked", "--offline", "--no-sync", "python"],
            ["uv", "run", "--locked", "--offline", "--no-sync", "python", "-B"],
        ), where
        seen.add(module)
        count += 1
    assert seen == MODULES
    # 76 original invocations, eight with Python -B and nine sandbox steps.
    assert count == 76 + 8 + 9


def test_disposable_walkthrough(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from scripts import consumer_kind, database, network

    target = [
        "--profile",
        "isolated-network-local",
        "--consumer",
        "sandbox",
        "--docker-context",
        "default",
        "--state-root",
        "$HOME/sandbox-kind-state",
        "--https-port",
        "18443",
    ]
    steps = []
    for where, words in commands():
        if "sandbox" not in words:
            continue
        module, action, *arguments = words[words.index("-m") + 1 :]
        assert arguments[: len(target)] == target, where
        steps.append((module, action, arguments[len(target) :]))
    execute = ["--execute"]
    assert steps == [
        ("scripts.consumer_kind", "up", []),
        ("scripts.database", "apply", []),
        ("scripts.consumer_kind", "up", execute),
        ("scripts.consumer_kind", "health", execute),
        ("scripts.network", "health", execute),
        ("scripts.database", "apply", execute),
        ("scripts.database", "health", execute),
        ("scripts.consumer_kind", "down", []),
        ("scripts.consumer_kind", "down", [*execute, "--confirm-delete", "sandbox-local"]),
    ]
    # Only fixed, effect-free calls. Never forward a command or live flag from Markdown.
    state = tmp_path / "state"
    target[target.index("--state-root") + 1] = str(state)
    assert consumer_kind.main(["up", *target]) == 1
    assert "existing ordinary directory" in capsys.readouterr().out
    state.mkdir(mode=0o700)
    for entry, action in (
        (consumer_kind, "up"),
        (database, "apply"),
        (network, "health"),
        (consumer_kind, "down"),
    ):
        assert entry.main([action, *target]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["cluster"] == "sandbox-local"
        assert result["execution"] == "not-performed"
    assert not list(state.iterdir())


@pytest.mark.integration
def test_registered_examples_match_launcher_help() -> None:
    launcher = "clusters/local-kind/registered-kind"
    help_text = subprocess.check_output(
        ["bash", ROOT / launcher / "run.sh", "--help"], text=True, timeout=5
    )
    forms = [
        line.split() for line in help_text.split("Commands\n")[1].split("\n\n")[0].splitlines()
    ]
    recipes = INVENTORY["just"][launcher + "/mod.just"]
    aliases = INVENTORY["just"]["justfile"]
    assert {form[0] for form in forms} == recipes.keys()
    guide = (ROOT / "docs/registered-kind-targets.md").read_text()
    rows = {
        cells[0].content.strip("`"): cells[1].content
        for cells in table_rows(guide, heading="Use Just")
    }
    assert f"bash {launcher}/run.sh --help" in inline_code(guide)
    assert "just --list kind" in inline_code(guide)
    assert rows == {name: "Yes" if name in aliases else "No" for name in recipes}

    check_registered_arguments(forms, aliases, recipes, guide)


def check_registered_arguments(
    forms: list[list[str]], aliases: dict[str, str], recipes: dict[str, str], guide: str
) -> None:
    native = []
    just_routes = set()
    for where, words in commands():
        if words[0] == "just":
            if words[1] != "kind":
                assert words[1] in aliases, where
            args = words[2:] if words[1] == "kind" else words[1:]
            just_routes.add(args[0])
        elif words[:2] == ["bash", "$REGISTERED_KIND"]:
            args = words[2:]
            native.append(args)
        else:
            continue
        if args[0] == "delegation":
            if args[2] == "refresh":
                assert len(args) == 4, where
            else:
                sizes = {"configure": (5, 6), "health": (5, 6), "withdraw": (6,), "qualify": (5,)}
                assert len(args) in sizes[args[3]], where
        else:
            assert any(args[0] == form[0] and len(args) == len(form) for form in forms), where
    assert just_routes == {"delegation", "bootstrap", "collect-audit", "qualify-baseline"}
    assert {args[0] for args in native} == recipes.keys() - {"delegation"}
    check_installed_routes(guide, aliases, native)


def check_installed_routes(guide: str, aliases: dict[str, str], native: list[list[str]]) -> None:
    installed = [
        shlex.split(code)[1:]
        for code in inline_code(guide)
        if code.startswith("k8s-infrastructure ") and " COMMAND " not in code
    ]
    assert {args[0] for args in installed} == aliases.keys()
    for args in installed:
        assert args[1:3] == ["--provider", "$PROVIDER_CHECKOUT"]
        assert [args[0], *args[3:]] in native

    # Exercise routing only with fixed fixtures, never with Markdown arguments.
    approval = ["plan", "sha256", "operator", "utc"]
    cases = {
        "register": ["environment", "candidate"],
        "plan": ["environment"],
        "apply": approval,
        "verify": ["plan"],
        "bootstrap": ["environment"],
        "plan-destroy": ["environment"],
        "destroy": approval,
    }
    assert cases.keys() == aliases.keys()
    for route, fields in cases.items():
        target = ["fixture/sandbox", *fields]
        for argv in (
            ["--provider", str(ROOT), *target],
            [target[0], f"--provider={ROOT}", *fields],
            [*target, "--provider", str(ROOT)],
            [f"--provider={ROOT}", "--", *target],
        ):
            with patch("os.execv", side_effect=SystemExit(0)) as launch, pytest.raises(SystemExit):
                main([route, *argv])
            launch.assert_called_once_with(
                "/bin/bash",
                ["bash", str(ROOT / "clusters/local-kind/registered-kind/run.sh"), route, *target],
            )


def test_documentation_spelling_is_stricter_than_an_abbreviating_parser() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--example")
    with pytest.raises(SystemExit) as error:
        check_spelling(parser, ["--exam", "value"])
    assert error.value.code == 2
    assert parser.parse_args(["--exam", "value"]).example == "value"


@pytest.mark.parametrize("module", ["scripts.consumer_kind", "scripts.network", "scripts.database"])
def test_disposable_parsers_are_strict_before_documentation_checks(module: str) -> None:
    assert not parser_for(module).allow_abbrev


@pytest.mark.parametrize(
    "options",
    [
        ["--provider", "first", "--provider=second"],
        ["--provider=first", "--provider", "first"],
        ["--provider="],
        ["--provider", ""],
        ["--provider"],
        ["--prov", "first"],
        ["--", "--provider=first"],
    ],
)
def test_invalid_checkout_stops_before_lookup(options: list[str], capsys) -> None:
    with (
        patch.object(Path, "resolve", side_effect=AssertionError("checkout lookup")),
        patch("os.execv", side_effect=AssertionError("handoff")),
        pytest.raises(SystemExit) as refusal,
    ):
        main(["plan", "fixture/sandbox", "environment", *options])
    assert refusal.value.code == 2
    output = capsys.readouterr()
    assert not output.out and "error:" in output.err


@pytest.mark.parametrize(
    "options",
    [
        ["--profile", "pilot", "--profile=retained-434"],
        ["--profile=pilot", "--profile", "pilot"],
        ["--plan-sha256=a", "--plan-sha256", "b"],
        ["--expected-cluster-uid", "saved", "--expected-cluster-uid=saved"],
        ["--plan-sha256="],
        ["--expected-cluster-uid", ""],
    ],
)
def test_invalid_rehearsal_options_refuse_preview(options: list[str], capsys) -> None:
    with pytest.raises(SystemExit) as refusal:
        main(["preview", "observe", *options])
    assert refusal.value.code == 2
    output = capsys.readouterr()
    assert not output.out and "error:" in output.err
