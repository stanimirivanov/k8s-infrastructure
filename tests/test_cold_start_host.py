"""Replay the Linux and Docker evidence boundaries without a daemon."""

import json
import os
import struct
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from scripts.providers.local_kind.minimal_demo import bootstrap
from src.k8s_infrastructure_provider.isolated import Target


def test_native_process_requires_expected_executable_and_host_namespace():
    pid = os.getpid()
    executable = Path("/proc/self/exe").resolve().name
    assert bootstrap.native_process(pid, executable)
    with pytest.raises(ValueError, match="physical host"):
        bootstrap.native_process(pid, "unrelated-daemon")


def test_unix_peer_must_be_root(monkeypatch):
    connection = MagicMock()
    monkeypatch.setattr(bootstrap.socket, "socket", lambda *_: connection)
    credentials = connection.__enter__.return_value.getsockopt
    credentials.return_value = struct.pack("3i", 123, 0, 0)
    assert bootstrap.peer("/fake") == 123
    credentials.return_value = struct.pack("3i", 123, 1000, 1000)
    with pytest.raises(ValueError, match="rootful"):
        bootstrap.peer("/fake")


def test_activated_daemon_requires_native_listener_and_unambiguous_stores(tmp_path, monkeypatch):
    target = Target("qual-cold", "default", tmp_path, "minimal-demo")
    with pytest.raises(ValueError, match="Native Unix"):
        bootstrap.physical_engine(target, "tcp://foreign")
    root = tmp_path / "docker"
    images = tmp_path / "images"
    root.mkdir()
    images.mkdir()
    config = tmp_path / "config.toml"
    config.write_text(f'root = "{images}"')
    info: dict[str, object] = dict(
        Driver="overlayfs",
        CgroupVersion="2",
        CgroupDriver="systemd",
        MemoryLimit=True,
        SwapLimit=True,
        CpuCfsQuota=True,
        PidsLimit=True,
        DockerRootDir=str(root),
    )

    def command(target, args):
        if args[0] == "systemctl":
            return "4321"
        assert args[3] == "info"
        return json.dumps(info)

    monkeypatch.setattr(bootstrap.operations.lifecycle.runtime, "command", command)
    monkeypatch.setattr(bootstrap.host, "physical_filesystem", Mock())
    adapter = bootstrap.compat.bootstrap
    monkeypatch.setattr(adapter, "peer", lambda path: 1 if path == "/fake" else 321)

    def native(pid, name):
        if name == "dockerd":
            assert pid == 4321
            return ["dockerd", "--containerd=/fake-containerd"]
        assert pid == 321 and name == "containerd"
        return ["containerd", "--config", str(config)]

    monkeypatch.setattr(adapter, "native_process", native)
    original = Path.read_text

    def read(path, *args, **kwargs):
        if path == Path("/proc/net/unix"):
            return "header\n0 0 0 0 0 0 123 /fake\n"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    descriptor = tmp_path / "listener"
    descriptor.symlink_to("socket:[123]")
    monkeypatch.setattr(Path, "iterdir", lambda path: iter([descriptor]))

    def observe():
        return bootstrap.physical_engine(target, "unix:///fake")

    assert observe() == {"runtime": [root, images], "images": [images], "retained": [root]}
    config.write_text('imports=["fragment"]')
    with pytest.raises(ValueError, match="Imported"):
        observe()
    info["SecurityOptions"] = ["name=rootless"]
    with pytest.raises(ValueError, match="Rootless"):
        observe()
    descriptor.unlink()
    descriptor.symlink_to("socket:[124]")
    with pytest.raises(ValueError, match="listener"):
        observe()
    with pytest.raises(ValueError, match="Ambiguous"):
        bootstrap.option(["--root=a", "--root", "b"], "--root", "default")


@pytest.mark.parametrize("outcome", [0, 1, "timeout"])
def test_kind_retains_failed_nodes_and_terminates_timed_out_group(tmp_path, monkeypatch, outcome):
    target = Target("qual-cold", "default", tmp_path, "minimal-demo")
    popen = MagicMock()
    process = popen.return_value.__enter__.return_value
    monkeypatch.setattr(subprocess, "Popen", popen)
    terminate = Mock()
    monkeypatch.setattr(bootstrap.compat.bootstrap.failure, "terminate", terminate)
    if outcome == "timeout":
        process.wait.side_effect = subprocess.TimeoutExpired("kind", 12)
        with pytest.raises(subprocess.TimeoutExpired):
            bootstrap.run_kind(target, {}, 12)
        terminate.assert_called_once_with(process)
    elif outcome:
        process.wait.return_value = outcome
        with pytest.raises(subprocess.CalledProcessError):
            bootstrap.run_kind(target, {}, 12)
    else:
        process.wait.return_value = 0
        bootstrap.run_kind(target, {}, 12)
    process.wait.assert_called_once_with(timeout=12)
    assert "--retain" in popen.call_args.args[0]
    assert popen.call_args.kwargs["start_new_session"] is True
