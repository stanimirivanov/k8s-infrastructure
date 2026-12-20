"""Exercise bounded native reads, cancellation and ownership without a cluster."""

import os
import signal
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import peak_observation as api
from scripts import resource_peaks as peaks
from scripts.providers.local_kind.profile import MINIMAL_PROFILE, Target
from src.k8s_infrastructure_provider.resource_peaks import compat
from tests.test_peak_sampling import REF, cgroup


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "linux", reason="Linux descriptor and signal boundary")
@pytest.mark.parametrize("cancel", [False, True])
def test_stalled_kubectl_is_reaped_on_deadline_or_cancellation(tmp_path, monkeypatch, cancel):
    target = Target("qual-peaks", "local", tmp_path, MINIMAL_PROFILE)
    pid = tmp_path / "pid"
    script = tmp_path / "kubectl"
    script.write_text(
        f'#!/bin/sh\necho $$ > "{pid}"\n'
        + ('kill -TERM "$PPID"\n' if cancel else "")
        + "exec sleep 30\n"
    )
    script.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.defpath}")
    handlers = [signal.getsignal(sig) for sig in (signal.SIGALRM, signal.SIGTERM)]
    with pytest.raises(KeyboardInterrupt if cancel else TimeoutError), peaks.operation_limit(5):
        api.read_api(target, "private", "/api/v1/namespaces/kube-system", timeout=1)
    assert not Path("/proc", pid.read_text().strip()).exists()
    assert [signal.getsignal(sig) for sig in (signal.SIGALRM, signal.SIGTERM)] == handlers


def test_alarm_interrupts_and_restores_handler():
    with pytest.raises(TimeoutError, match="collector deadline"), peaks.operation_limit(3):
        signal.raise_signal(signal.SIGALRM)


@pytest.mark.parametrize(
    "damage", ["duplicate", "missing", "size", "overflow", "text", "population", "redirect"]
)
def test_invalid_counters_are_missing_never_zero(tmp_path, damage):
    root = tmp_path / "group"
    cgroup(root)
    if damage == "duplicate":
        with (root / "cpu.stat").open("a") as out:
            out.write("usage_usec 12\n")
    elif damage == "missing":
        (root / "cpu.stat").write_text("")
    elif damage == "population":
        (root / "cgroup.events").write_text("populated 2")
    elif damage == "redirect":
        (root / "memory.peak").unlink()
        (root / "memory.peak").symlink_to(root / "memory.current")
    else:
        (root / "memory.peak").write_text(
            {"size": "1" * 8193, "overflow": str(2**64), "text": "?"}[damage]
        )
    assert peaks.cgroup_sample(root, lambda: 0, with_population=True) is None


def test_scope_search_is_bounded_and_rejects_duplicate_ids(tmp_path, monkeypatch):
    root = tmp_path / "kubepods.slice"
    nested = root / "kubepods-burstable.slice"
    name = f"cri-containerd-{REF}.scope"
    (nested / name).mkdir(parents=True)
    (root / "cpu.stat").touch()
    (root / "foreign").mkdir()
    (root / "foreign" / name).mkdir()
    assert api.container_scopes(tmp_path) == {REF: nested / name}
    (root / name).mkdir()
    with pytest.raises(ValueError, match="Duplicate"):
        api.container_scopes(tmp_path)
    monkeypatch.setattr(compat.native, "SCOPE_LIMIT", 1)
    with pytest.raises(ValueError, match="bound"):
        api.container_scopes(tmp_path)


def test_redirected_cgroup_or_store_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(compat.native.host, "mount_records", lambda: [])
    root = tmp_path / "kubepods.slice"
    root.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="Unexpected"):
        api.container_scopes(tmp_path)
    with pytest.raises(ValueError, match="redirected"):
        api.physical_ids({"root": root}, "boot")


def test_disk_counters_recheck_identity_after_read(tmp_path, monkeypatch):
    paths = {"account": tmp_path}
    expected = {"account": {"filesystemId": "fs"}}
    monkeypatch.setattr(compat.native, "physical_ids", Mock(side_effect=[expected, {}]))
    with pytest.raises(ValueError, match="during observation"):
        api.observe_filesystems(paths, expected, "boot")


@pytest.mark.parametrize("event", ["oom", "oom_kill", "stale", "redirect"])
def test_tooling_events_share_the_verified_cgroup(tmp_path, monkeypatch, event):
    identity = cgroup(tmp_path / "tools")
    events = tmp_path / "tools/memory.events"
    if event == "redirect":
        (tmp_path / "foreign").write_text("oom 0\noom_kill 0\n")
        events.symlink_to(tmp_path / "foreign")
    else:
        events.write_text(f"oom {int(event == 'oom')}\noom_kill {int(event == 'oom_kill')}\n")
    monkeypatch.setattr(
        compat.native.host, "memory_observation", lambda _: {"tools": {"cgroupId": identity}}
    )
    request = {
        "memory": [
            {"kind": "workload"},
            {
                "kind": "tooling",
                "cgroup": str(events.parent),
                "id": "tools",
                "limitBytes": 100,
                "cpuMillicores": 1000,
            },
        ]
    }
    with pytest.raises((ValueError, OSError)):
        peaks.observe_tooling(request, {"tools": "changed" if event == "stale" else identity})


@pytest.mark.parametrize("field", ["--confirm-target", "--receipt", "--consumer"])
def test_wrong_selection_or_output_path_cannot_open_a_receipt(tmp_path, field, capsys):
    from tests.test_resource_peaks import PrivateReceiptTests

    args, receipt, _ = PrivateReceiptTests.invocation(tmp_path)
    args[args.index(field) + 1] = "foreign"
    assert peaks.main(args) == 1
    assert "diagnostic-canary" not in capsys.readouterr().out
    assert not receipt.exists()
