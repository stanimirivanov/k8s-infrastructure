"""Public operator argument contracts, independent of documentation examples."""

import json
import subprocess
import sys
from importlib import import_module
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ROUTES = [("consumer_kind", "up"), ("network", "health"), ("database", "apply")]


def selection(root: Path) -> list[str]:
    return [
        "--profile=isolated-network-local",
        "--consumer",
        "sandbox",
        "--docker-context",
        "default",
        "--state-root",
        str(root),
        "--https-port=18443",
    ]


def invoke(module, args, root):
    return subprocess.run(
        [sys.executable, "-B", "-m", f"scripts.{module}", *args],
        cwd=root,
        env={"PYTHONPATH": str(ROOT), "HOME": str(root), "PATH": ""},
        capture_output=True,
        text=True,
        timeout=15,
    )


@pytest.mark.integration
@pytest.mark.parametrize(("module", "action"), ROUTES)
def test_module_requires_exact_options(module, action, tmp_path):
    args = selection(tmp_path)
    preview = invoke(module, [action, *args], tmp_path)
    assert preview.returncode == 0, preview.stderr
    result = json.loads(preview.stdout)
    assert result["cluster"] == "sandbox-local"
    assert result["execution"] == "not-performed"
    args[1] = "--consu"
    refused = invoke(module, [action, *args], tmp_path)
    assert refused.returncode == 2
    assert not refused.stdout
    assert "--help" in refused.stderr
    assert not list(tmp_path.iterdir())


@pytest.mark.integration
@pytest.mark.parametrize(("module", "action"), ROUTES)
def test_module_rejects_repeated_selection_before_dispatch(module, action, tmp_path):
    result = invoke(
        module, [action, *selection(tmp_path), "--consumer=other", "--execute"], tmp_path
    )
    assert result.returncode == 2
    assert not result.stdout
    assert "other" not in result.stderr
    assert not list(tmp_path.iterdir())


@pytest.mark.integration
@pytest.mark.parametrize(("module", "action"), [("consumer_kind", "down"), ("network", "remove")])
@pytest.mark.parametrize(
    "confirmation", [[], ["--confirm-delete=sandbox-local "], ["--confirm-delete=Sandbox-local"]]
)
def test_removal_requires_exact_confirmation_before_access(tmp_path, module, action, confirmation):
    result = invoke(module, [action, *selection(tmp_path), "--execute", *confirmation], tmp_path)
    assert result.returncode == 2
    assert "--confirm-delete" in result.stderr
    assert not result.stdout
    assert not list(tmp_path.iterdir())


def invalid_options():
    common = {
        "--profile": "isolated-network-local",
        "--consumer": "sandbox",
        "--docker-context": "default",
        "--state-root": "private-value",
        "--https-port": "18443",
    }
    admission = {"--request": "private-value", "--host-id": "private-value"}
    removal = {"--confirm-delete": "sandbox-local"}
    extra = {
        "consumer_kind": removal,
        "network": {**admission, **removal, "--hostname": "sandbox.localhost"},
        "database": {**admission, "--delegation": "private-value"},
    }
    for module, action in ROUTES:
        for option, value in (common | extra[module]).items():
            route = action
            if option == "--confirm-delete":
                route = {"consumer_kind": "down", "network": "remove"}[module]
            yield module, route, [option[:-1], value]
            yield module, route, [option, value, f"{option}={value}"]
        yield module, action, ["--exec"]
        yield module, action, ["--execute", "--execute"]


@pytest.mark.parametrize(("module", "action", "options"), list(invalid_options()))
def test_ambiguous_options_stop_before_target_or_tool_access(
    tmp_path, module, action, options, capsys, monkeypatch
):
    entry = import_module(f"scripts.{module}")

    def forbidden(*args, **kwargs):
        pytest.fail("Argument refusal reached target selection or an external tool")

    monkeypatch.setattr(entry.Target, "__post_init__", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    # Replace the option under test so abbreviations are tested in isolation.
    target = selection(tmp_path)
    for index, token in enumerate(target):
        if token.startswith("--") and token.partition("=")[0].startswith(options[0]):
            del target[index : index + (1 if "=" in token else 2)]
            break
    with pytest.raises(SystemExit) as result:
        entry.main([action, *target, *options])
    assert result.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "--help" in captured.err
    assert "private-value" not in captured.err
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("module", "action"), [("consumer_kind", "down"), ("network", "remove")])
def test_exact_confirmation_is_forwarded_only_on_execution(tmp_path, monkeypatch, module, action):
    entry = import_module(f"scripts.{module}")
    calls = []

    def remove(self, target, confirmation):
        calls.append((target.name, confirmation))

    from src.k8s_infrastructure_provider.isolated import Lifecycle

    monkeypatch.setattr(Lifecycle, "down", remove)
    args = [action, *selection(tmp_path), "--confirm-delete=sandbox-local"]
    assert entry.main(args) == 0
    assert not calls
    assert entry.main(["--execute", *args]) == 0
    assert calls == [("sandbox-local", "sandbox-local")]
    assert not list(tmp_path.iterdir())
