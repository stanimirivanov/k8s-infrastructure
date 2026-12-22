"""Observe the installed command with simulated tools and a private target."""

import json
from pathlib import Path

import pytest

from src.k8s_infrastructure_provider.__main__ import main

ROOT = Path(__file__).resolve().parents[1]


def select(root):
    path = root / "selection.toml"
    path.write_text("""version = 1
profile = "isolated-network-local"
consumer = "sandbox"
docker_context = "local-engine"
https_port = 18443
""")
    path.chmod(0o600)
    return path


def test_reports_independent_failures(tmp_path, monkeypatch, capsys):
    selection = select(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(
        "src.k8s_infrastructure_provider.network.listener_available", lambda _: None
    )
    assert main(["disposable", "preflight", str(selection), str(tmp_path)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert {"docker", "kind", "kubectl", "helm", "network", "database", "profile"} <= set(
        result["blockers"]
    )
    assert result["execution"] == "not-performed"
    assert list(tmp_path.iterdir()) == [selection]


def test_foreign_context_never_reaches_daemon(tmp_path, monkeypatch, capsys):
    from src.k8s_infrastructure_provider import __main__ as probes
    from src.k8s_infrastructure_provider import network

    def fake(args, *unused, **options):
        if args[:3] == ["docker", "context", "inspect"]:
            return b'"ssh://private-marker"'
        if args[0] == "docker":
            assert args == ["docker", "--version"]
        assert args[:2] != ["kind", "get"]
        return b"bad"

    monkeypatch.setattr(probes, "checked_output", fake)
    monkeypatch.setattr(network, "listener_available", lambda _: False)
    assert main(["disposable", "preflight", str(select(tmp_path)), str(ROOT)]) == 1
    output = capsys.readouterr().out
    assert "private-marker" not in output
    assert {"context", "listener"} <= set(json.loads(output)["blockers"])


def laptop(monkeypatch, tmp_path):
    from src.k8s_infrastructure_provider import __main__ as probes
    from src.k8s_infrastructure_provider import network

    responses = {
        "docker --version": "Docker version 29.0.0, build fixture",
        "docker context inspect": '"unix:///private-marker"',
        "kind version": "kind v0.31.0 go1.25 linux/amd64",
        "kind get clusters": "different",
        "kubectl version": '{"clientVersion":{"gitVersion":"v1.35.0"},"kustomizeVersion":"v5.7.1"}',
        "helm version": "v4.1.4",
        "info": json.dumps(
            {
                "os": "linux",
                "architecture": "amd64",
                "cpus": 8,
                "memory": 12 * 1024**3,
                "root": str(tmp_path),
                "version": "29.0.0",
            }
        ),
        "stats": "20.00% 2GiB / 12GiB",
        "ps": "unrelated",
        "image inspect": "linux/amd64",
    }

    def fake(args, *unused, **options):
        assert options["timeout"] <= 10
        assert options["env"]["DOCKER_CONTEXT"] == "local-engine"
        assert "DOCKER_HOST" not in options["env"]
        if args[:2] == ["docker", "--context"]:
            assert args[2] == "local-engine"
            args = args[3:]
        for prefix, reply in responses.items():
            if args[: len(prefix.split())] == prefix.split():
                return reply.encode()
        raise AssertionError(args)

    monkeypatch.setattr(probes, "checked_output", fake)
    monkeypatch.setattr(network, "listener_available", lambda _: None)
    monkeypatch.setattr(
        "src.k8s_infrastructure_provider.isolated._preflight._available", lambda: 10 * 1024**3
    )
    return responses


def test_reports_free_resources_separately_and_checks_local_image(tmp_path, monkeypatch, capsys):
    replies = laptop(monkeypatch, tmp_path)
    args = ["disposable", "preflight", str(select(tmp_path)), str(ROOT)]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["observed"]["engineFreeBytes"] == 10 * 1024**3
    assert result["observed"]["dockerFreeDiskBytes"] > 0
    assert "upstream" in result["unknowns"]
    replies.update(stats="450.00% 5GiB / 12GiB", ps="sandbox-local-worker")
    replies["image inspect"] = ""
    assert main(args) == 1
    output = capsys.readouterr().out
    assert "private-marker" not in output
    assert {"freeCpu", "freeMemory", "nodeImage", "containers"} <= set(
        json.loads(output)["blockers"]
    )
    assert not (tmp_path / ".local").exists()


def test_creation_refuses_drift_under_lock(tmp_path, monkeypatch, capsys):
    from scripts.providers.local_kind.lifecycle import operations
    from src.k8s_infrastructure_provider.isolated import Target

    replies = laptop(monkeypatch, tmp_path)
    assert main(["disposable", "preflight", str(select(tmp_path)), str(ROOT)]) == 0
    capsys.readouterr()
    from src.k8s_infrastructure_provider.__main__ import _command

    monkeypatch.setattr(operations.runtime, "command", _command)
    replies["stats"] = "10.00% 8GiB / 12GiB"
    target = Target("sandbox", "local-engine", tmp_path, "isolated-network-local", 18443)
    monkeypatch.setattr(operations, "listener", lambda target: None)

    def refuse(*args):
        raise AssertionError("reserved before checking free memory")

    monkeypatch.setattr(operations.state, "reserve", refuse)
    for create in (operations.create, operations.ensure):
        with pytest.raises(ValueError, match="freeMemory"):
            create(target)
    assert not target.directory.exists()


def test_low_host_memory_unsupported_engine_and_partial_inputs(tmp_path, monkeypatch, capsys):
    import shutil
    from types import SimpleNamespace

    from src.k8s_infrastructure_provider.isolated import _preflight

    replies = laptop(monkeypatch, tmp_path)
    root = tmp_path / "checkout"
    folder = Path("clusters/local-kind/isolated-network-local")
    shutil.copytree(ROOT / folder, root / folder)
    (root / folder / "database/releases.json").write_text("private-marker")
    replies["info"] = json.dumps(json.loads(replies["info"]) | {"architecture": "arm64", "cpus": 2})
    replies["kind get clusters"] = "sandbox-local"
    replies["helm version"] = "v3.0.0"
    monkeypatch.setattr(_preflight, "_available", lambda: 1024**3)
    monkeypatch.setattr(
        _preflight.os, "statvfs", lambda _: SimpleNamespace(f_bavail=0, f_frsize=4096)
    )
    (tmp_path / ".local").mkdir(mode=0o700)
    (tmp_path / ".local/sandbox-local.owner.json").touch(mode=0o600)
    assert main(["disposable", "preflight", str(select(tmp_path)), str(root)]) == 1
    output = capsys.readouterr().out
    assert "private-marker" not in output
    assert set(json.loads(output)["blockers"]) == {
        "state",
        "target",
        "database",
        "helm",
        "stateDisk",
        "dockerDisk",
        "hostMemory",
        "architecture",
        "engineCpu",
        "freeCpu",
    }


def test_busy_root_and_unreadable_usage_are_blockers(tmp_path, monkeypatch, capsys):
    from src.k8s_infrastructure_provider.isolated import Target

    replies = laptop(monkeypatch, tmp_path)
    replies["stats"] = "private-marker"
    selection = select(tmp_path)
    target = Target("sandbox", "local-engine", tmp_path, "isolated-network-local", 18443)
    with target.mutation():
        assert main(["disposable", "preflight", str(selection), str(ROOT)]) == 1
    output = capsys.readouterr().out
    assert "private-marker" not in output
    assert set(json.loads(output)["blockers"]) == {"state", "usage"}
    assert list(tmp_path.iterdir()) == [selection]
