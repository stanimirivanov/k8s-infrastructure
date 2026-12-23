"""Exercise network recovery against persistent isolated state and synthetic native effects."""

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from scripts.capabilities.network.runtime import operations
from scripts.providers.local_kind.lifecycle import operations as lifecycle
from scripts.providers.local_kind.profile import Target
from scripts.providers.local_kind.runtime import operations as runtime
from scripts.providers.local_kind.state import operations as state
from tests.test_consumer_kind import ENDPOINT, UID, nodes, ready


@pytest.fixture
def target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Target:
    target = Target("sample", "local-engine", tmp_path, "isolated-network-local", 18443)
    record = state.reserve(target, ENDPOINT)
    state.save(
        target,
        record
        | {
            "phase": "partial",
            "incarnation": UID,
            "nodeIds": {key: value["id"] for key, value in nodes(target).items()},
        },
    )
    for name, result in {
        "prerequisites": ENDPOINT,
        "clusters": [target.name],
        "node_identity": nodes(target),
        "incarnation": UID,
        "verify_context": None,
        "command": "",
        "tools": {},
        "kubectl": json.dumps(ready(target)),
    }.items():
        monkeypatch.setattr(runtime, name, Mock(return_value=result))
    return target


@pytest.fixture
def network():
    assets = Mock()
    assets.download.return_value = ()
    api = {
        "apiVersion": "v1",
        "kind": "CustomResourceDefinition",
        "metadata": {"name": "gatewayclasses.gateway.networking.k8s.io"},
    }
    assets.render.return_value = [api], []
    assets.labels.return_value = {}
    assets.selection.return_value = {"cilium": {"version": "1"}, "gateway": {"version": "2"}}
    return replace(operations, assets=assets, kube=Mock(return_value=json.dumps({"items": [api]})))


@pytest.mark.parametrize("phase", ["creating", "ready", "deleting"])
def test_resume_preserves_ineligible_phase(target: Target, network, phase: str) -> None:
    state.save(target, state.load(target) | {"phase": phase})
    owner = target.path("owner.json")
    before = owner.read_bytes()
    with pytest.raises(ValueError, match="inspect"):
        network.resume(target)
    network.kube.assert_not_called()
    network.assets.download.assert_not_called()
    assert owner.read_bytes() == before


@pytest.mark.parametrize("phase", ["partial", "provisioned"])
def test_resume_excludes_teardown_and_completes_once(target: Target, network, phase: str) -> None:
    record = state.load(target) | {"phase": phase}
    state.save(target, record)

    def competing_removal():
        with pytest.raises(ValueError, match="lock"):
            lifecycle.down(target, target.name)
        assert state.load(target) == record
        return ()

    network.assets.download.side_effect = competing_removal
    assert network.resume(target)["incarnation"] == UID
    assert state.load(target) == record | {"phase": "ready"}
    assert lifecycle.health(target)["incarnation"] == UID


def test_resume_stops_before_writes_when_selection_changes(target: Target, network) -> None:
    deleting = state.load(target) | {"phase": "deleting"}

    def changed():
        state.save(target, deleting)
        return ()

    network.assets.download.side_effect = changed
    with pytest.raises(ValueError, match="inspect"):
        network.resume(target)
    assert state.load(target) == deleting
    assert all("get" in call.args[1] for call in network.kube.call_args_list)


def test_resume_preserves_change_during_readiness(target: Target, network) -> None:
    deleting = state.load(target) | {"phase": "deleting"}

    def wait(_, args):
        if args[0] == "wait":
            state.save(target, deleting)
        return json.dumps(ready(target))

    with (
        patch.object(runtime, "kubectl", side_effect=wait),
        pytest.raises(ValueError, match="inspect"),
    ):
        network.resume(target)
    assert state.load(target) == deleting


@pytest.mark.parametrize("missing", [{"incarnation": None}, {"nodeIds": {}}])
def test_no_recovery_without_full_identity(target: Target, network, missing) -> None:
    record = state.load(target) | missing
    state.save(target, record)
    with pytest.raises(ValueError, match="inspect"):
        network.resume(target)
    network.kube.assert_not_called()
    assert state.load(target) == record


@pytest.mark.integration
def test_new_process_observes_lock_then_reloads_interrupted_state(target: Target, network) -> None:
    record = state.load(target)
    with patch("os.replace", side_effect=KeyboardInterrupt), pytest.raises(KeyboardInterrupt):
        network.resume(target)
    assert state.load(target) == record
    assert network.resume(target)["incarnation"] == UID
    args = [
        sys.executable,
        "-m",
        "scripts.network",
        "apply",
        "--execute",
        "--profile",
        target.profile,
        "--consumer",
        target.consumer,
        "--https-port",
        "18443",
        "--docker-context",
        target.docker_context,
        "--state-root",
        str(target.state_root),
    ]

    def refused():
        result = subprocess.run(
            args,
            env={"PATH": "", "HOME": str(target.state_root)},
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert result.returncode == 1, result.stderr
        return result.stdout

    with target.mutation():
        assert "lock busy" in refused()
    assert "unfinished creation" in refused()
    assert state.load(target) == record | {"phase": "ready"}


def test_resume_checks_owner_after_inventory_before_first_apply(target: Target, network) -> None:
    record = state.load(target) | {"phase": "deleting"}

    def inspect(_, args, *items, **kwargs):
        if items:
            state.save(target, record)
        return ""

    network.kube.side_effect = inspect
    with pytest.raises(ValueError, match="inspect"):
        network.resume(target)
    assert all("get" in call.args[1] for call in network.kube.call_args_list)
    assert state.load(target) == record


def test_resume_refuses_ambiguous_owner_on_reread(target: Target, network) -> None:
    path = target.path("owner.json")
    data = path.read_bytes().replace(b'"phase"', b'"phase":"deleting","phase"')

    def change_owner():
        path.write_bytes(data)
        return ()

    network.assets.download.side_effect = change_owner
    with pytest.raises(ValueError, match="inspect"):
        network.resume(target)
    assert all("get" in call.args[1] for call in network.kube.call_args_list)
    assert path.read_bytes() == data
