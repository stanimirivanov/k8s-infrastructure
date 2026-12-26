"""Compare the installed selection with the checkout without contacting native tools."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import consumer_kind
from scripts.providers.local_kind.lifecycle import operations
from src.k8s_infrastructure_provider.cli import main

SELECTION = """version = 1
profile = "isolated-network-local"
consumer = "sandbox"
docker_context = "default"
https_port = 18443
"""


@pytest.fixture
def selection(tmp_path: Path) -> Path:
    path = tmp_path / "selection.toml"
    path.write_text(SELECTION)
    path.chmod(0o600)
    return path


def preview(path: Path) -> int:
    with (
        patch("subprocess.Popen", side_effect=AssertionError("native access")),
        patch("os.execv", side_effect=AssertionError("unexpected forwarding")),
    ):
        return main(["disposable", "preview", str(path)])


def test_same_preview_as_checkout_in_a_fresh_directory(selection, tmp_path, capsys, monkeypatch):
    args = [
        "up",
        "--profile",
        "isolated-network-local",
        "--consumer",
        "sandbox",
        "--docker-context",
        "default",
        "--https-port",
        "18443",
        "--state-root",
        str(tmp_path),
    ]
    assert consumer_kind.main(args) == 0
    expected = json.loads(capsys.readouterr().out)
    monkeypatch.chdir(tmp_path.parent)
    assert preview(selection) == 0
    result = json.loads(capsys.readouterr().out)
    assert result.pop("localOwner") == "absent"
    assert result == expected
    assert result["execution"] == "not-performed"
    assert "scripts.consumer_kind up" in result["approval"]
    assert list(tmp_path.iterdir()) == [selection]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("version = 1", "version = 2"),
        ("version = 1", "version = true"),
        ("sandbox", "perfeng"),
        ("default", "bad/context"),
        ("18443", "80"),
        ("18443", "65536"),
        ("18443", "true"),
        ("isolated-network-local", "minimal-demo"),
        ("18443", "18443\nexecute = true"),
        ("18443", "18443\nconsumer = 'other'"),
        ('consumer = "sandbox"', ""),
        ('"default"', '["invalid"]'),
        ('"default"', '"private-marker"\nsecret = "private-marker"'),
    ],
)
def test_invalid_selection_fails_closed(selection, old, new, capsys):
    selection.write_text(SELECTION.replace(old, new))
    assert preview(selection) == 1
    streams = capsys.readouterr()
    assert not streams.out and "private-marker" not in streams.err
    assert "selection" in streams.err


def test_reconnect_checks_owner_without_reading_credentials(selection, capsys):
    target = consumer_kind.Target(
        "sandbox", "default", selection.parent, "isolated-network-local", 18443
    )
    state = operations.state
    owner = state.reserve(target, "unix:///private-marker")
    owner_path = target.path("owner.json")
    original = owner_path.read_bytes()
    assert preview(selection) == 1
    owner.update(
        phase="ready",
        incarnation="b0d8f12d-42ad-4eea-9303-ffaba205b01b",
        nodeIds={"sandbox-local-worker": "a" * 64, "sandbox-local-control-plane": "b" * 64},
    )
    state.save(target, owner)
    target.path("kubeconfig").write_text("private-marker")
    assert preview(selection) == 0
    streams = capsys.readouterr()
    result = json.loads(streams.out)
    assert result["localOwner"] == "matching" and result["action"] == "health"
    assert "private-marker" not in streams.out + streams.err
    before = owner_path.read_bytes()
    ambiguous = before.replace(
        b'"sandbox-local-worker"',
        rb'"sandbox-local-\u0077orker":"private-marker","sandbox-local-worker"',
    )
    owner_path.write_bytes(ambiguous)
    assert preview(selection) == 1
    streams = capsys.readouterr()
    assert not streams.out and "inspect" in streams.err and "private-marker" not in streams.err
    assert owner_path.read_bytes() == ambiguous
    owner_path.write_bytes(before)
    for old, new in (("default", "other"), ("18443", "19443"), ("sandbox", "another")):
        selection.write_text(SELECTION.replace(old, new))
        assert preview(selection) == 1
        assert owner_path.read_bytes() == before
    selection.write_text(SELECTION)
    for bad in (
        {"nonce": 4},
        {"nodeIds": {"other": "a" * 64}},
        {"incarnation": "invalid"},
        {"endpoint": "remote"},
        {"profileDigest": "stale"},
    ):
        owner_path.write_text(json.dumps(owner | bad))
        assert preview(selection) == 1
    owner_path.write_bytes(original)
    assert preview(selection) == 1


@pytest.mark.parametrize(
    "case",
    ["missing", "shared", "symlink", "relative", "mode", "directory", "orphan", "transition"],
)
def test_private_input_and_state_required(selection, case, monkeypatch):
    root = selection.parent
    if case == "missing":
        selection.unlink()
    elif case == "shared":
        (root / "other").hardlink_to(selection)
    elif case == "symlink":
        selection.rename(root / "actual")
        selection.symlink_to(root / "actual")
    elif case == "relative":
        monkeypatch.chdir(root)
        selection = Path(selection.name)
    elif case == "mode":
        selection.chmod(0o644)
    elif case == "directory":
        root.chmod(0o755)
    else:
        directory = root / ".local"
        directory.mkdir(mode=0o700)
        suffix = "transition.json" if case == "transition" else "kind.yaml"
        (directory / f"sandbox-local.{suffix}").touch(mode=0o600)
    assert preview(selection) == 1
