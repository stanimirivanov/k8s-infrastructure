"""Private Docker forwarding never grants access by a mutable name alone."""

import json
import sys
from unittest.mock import Mock

import pytest

from scripts import bounded_docker as worker
from src.k8s_infrastructure_provider.isolated import Target


@pytest.fixture
def policy(tmp_path):
    target = Target("qual-test", "default", tmp_path, "minimal-demo")
    value = worker.policy(target, "n", tmp_path)
    name = target.name + "-worker"
    worker.write_receipt(
        tmp_path / f"{name}.json",
        dict(target=target.name, nonce="n", phase="started", id="a" * 64, name=name),
    )
    return value


@pytest.mark.parametrize(
    "args",
    [
        ["info"],
        ["version"],
        ["ps"],
        ["inspect", "node"],
        ["image", "inspect", "node"],
        ["network", "inspect", "kind"],
    ],
)
def test_reviewed_observations_pass_through(args, policy):
    assert worker.forward(args, policy) == args


@pytest.mark.parametrize(
    "args",
    [
        ["logs", "--follow", "NODE"],
        ["exec", "-it", "-e", "A=b", "NODE", "true"],
        ["cp", "NODE:/from", "dest"],
        ["cp", "src", "NODE:/to"],
    ],
)
def test_owned_operations_resolve_exact_id(args, policy):
    command = [a.replace("NODE", "qual-test-local-worker") for a in args]
    assert worker.forward(command, policy) == [a.replace("NODE", "a" * 64) for a in args]
    with pytest.raises(ValueError, match="immutable"):
        worker.forward(command, dict(policy, nonce="stale"))


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["cp", "a", "b"],
        ["exec", "-e"],
        ["exec", "-e", "bad-key=x", "other"],
        ["logs", "-f"],
        ["image", "pull", "node"],
        ["network", "inspect", "other"],
    ],
)
def test_incomplete_or_mutating_command_is_refused(args, policy):
    with pytest.raises(ValueError):
        worker.forward(args, policy)


def test_launcher_refuses_redirected_directory_and_missing_docker(tmp_path, monkeypatch):
    target = Target("qual-test", "default", tmp_path, "minimal-demo")
    redirected = tmp_path / "redirected"
    redirected.symlink_to(tmp_path)
    with pytest.raises(ValueError, match="Redirected"):
        worker.prepare(target, "n", redirected)
    monkeypatch.setattr(worker.shutil, "which", lambda _: None)
    with pytest.raises(ValueError, match="unavailable"):
        worker.prepare(target, "n", tmp_path / "new")
    assert not (tmp_path / "new").exists()
    with pytest.raises(ValueError, match="minimal-demo"):
        worker.policy(Target("qual-test", "default", tmp_path), "n", tmp_path)


def test_bad_worker_context_never_executes_or_prints_private_paths(
    tmp_path, policy, monkeypatch, capsys
):
    path = tmp_path / "private"
    monkeypatch.setenv("BOUNDED_DOCKER_POLICY", str(path))
    monkeypatch.setenv("BOUNDED_DOCKER_REAL", "relative")
    monkeypatch.setattr(sys, "argv", ["docker", "version"])
    execute = Mock(side_effect=AssertionError("unexpected execution"))
    monkeypatch.setattr("os.execve", execute)
    assert worker.main() == 1
    assert json.loads(capsys.readouterr().err)["failure"]["phase"] == "adapter-initialization"
    worker.write_receipt(path, dict(policy, journalDirectory=str(tmp_path / "absent")))
    assert worker.main() == 1
    stderr = capsys.readouterr().err
    assert json.loads(stderr)["failure"]["journalWriteFailed"]
    assert str(tmp_path) not in stderr
    execute.assert_not_called()
