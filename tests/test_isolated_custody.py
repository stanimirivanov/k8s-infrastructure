"""Operator-visible isolated state custody on a real temporary filesystem."""

import os
from pathlib import Path

import pytest

from scripts.capabilities.network.runtime import operations as network
from scripts.providers.local_kind.cli import main
from scripts.providers.local_kind.lifecycle import operations as lifecycle
from scripts.providers.local_kind.profile import Target
from scripts.providers.local_kind.state import operations as state
from tests.test_consumer_kind import ENDPOINT


def test_preview_refuses_public_root_without_disclosing_or_repairing_it(tmp_path: Path, capsys):
    tmp_path.chmod(0o755)
    result = main(
        [
            "up",
            "--consumer",
            "sandbox",
            "--profile",
            "isolated-local",
            "--docker-context",
            "default",
            "--state-root",
            str(tmp_path),
        ]
    )
    assert result == 1
    output = capsys.readouterr()
    assert "0700" in output.out
    assert str(tmp_path) not in output.out + output.err
    assert tmp_path.stat().st_mode & 0o777 == 0o755
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "suffix", ["owner.json", "kind.yaml", "kubeconfig", "transition.lock", "transition.json"]
)
@pytest.mark.parametrize("unsafe", ["mode", "shared", "redirect", "fifo"])
def test_reuse_refuses_unsafe_companions_without_mutation(tmp_path, suffix, unsafe):
    target = Target("sandbox", "default", tmp_path)
    state.reserve(target, ENDPOINT)
    path = target.path(suffix)
    path.touch(mode=0o600, exist_ok=True)
    other = tmp_path / "other"
    if unsafe == "mode":
        path.chmod(0o640)
    elif unsafe == "shared":
        other.hardlink_to(path)
    elif unsafe == "redirect":
        path.rename(other)
        path.symlink_to(other)
    else:
        path.unlink()
        os.mkfifo(path, 0o600)
    before = path.lstat()
    with pytest.raises(ValueError, match="0600"):
        lifecycle.health(target)
    assert path.lstat() == before


def test_changed_permissions_during_publication_preserve_owner(tmp_path, monkeypatch):
    target = Target("sandbox", "default", tmp_path)
    original = state.reserve(target, ENDPOINT)
    path = target.path("owner.json")
    before = path.read_bytes()
    sync = os.fsync

    def change_mode(fd):
        sync(fd)
        path.chmod(0o644)

    monkeypatch.setattr(os, "fsync", change_mode)
    with pytest.raises(ValueError, match="0600"):
        state.save(target, original | {"phase": "partial"})
    assert path.read_bytes() == before
    assert path.stat().st_mode & 0o777 == 0o644


def test_changed_file_on_open_is_not_used(tmp_path, monkeypatch):
    target = Target("sandbox", "default", tmp_path)
    state.reserve(target, ENDPOINT)
    path = target.path("owner.json")
    replacement = tmp_path / "replacement"
    replacement.touch(mode=0o600)
    replacement.write_bytes(path.read_bytes())
    original = os.open

    def change_file(name, flags, *args, **kwargs):
        if name == path:
            replacement.replace(path)
        return original(name, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", change_file)
    with pytest.raises(ValueError, match="changed"):
        state.load(target)


def test_reservation_checks_existing_directory_before_writing(tmp_path):
    target = Target("sandbox", "default", tmp_path)
    target.directory.mkdir()
    target.directory.chmod(0o750)
    with pytest.raises(ValueError, match="0700"):
        state.reserve(target, ENDPOINT)
    assert not list(target.directory.iterdir())


def test_exclusive_creation_and_atomic_replacement_stay_private(tmp_path):
    target = Target("sandbox", "default", tmp_path)
    original = state.reserve(target, ENDPOINT)
    owner = target.path("owner.json")
    before = owner.stat()
    with pytest.raises(ValueError, match="replacement"):
        state.reserve(target, ENDPOINT)
    assert owner.stat() == before
    state.save(target, original | {"phase": "partial"})
    assert not os.path.samestat(owner.stat(), before)
    assert state.load(target)["phase"] == "partial"
    assert target.directory.stat().st_mode & 0o7777 == 0o700
    for path in target.directory.iterdir():
        metadata = path.stat()
        assert metadata.st_mode & 0o7777 == 0o600
        assert metadata.st_nlink == 1
        assert metadata.st_uid == os.geteuid()


@pytest.mark.parametrize("operation", ["recover", "remove"])
def test_changed_custody_preserves_interrupted_state(tmp_path, operation):
    target = Target("sandbox", "default", tmp_path, "isolated-network-local", 18443)
    phase = "partial" if operation == "recover" else "deleting"
    state.save(target, state.reserve(target, ENDPOINT) | {"phase": phase})
    owner = target.path("owner.json")
    before = owner.read_bytes()
    config = target.path("kubeconfig")
    config.chmod(0o640)
    with pytest.raises(ValueError, match="0600"):
        if operation == "recover":
            network.resume(target)
        else:
            lifecycle.down(target, target.name)
    assert owner.read_bytes() == before
    assert config.stat().st_mode & 0o777 == 0o640


def test_changed_effective_user_cannot_reuse_state(tmp_path, monkeypatch):
    target = Target("sandbox", "default", tmp_path)
    state.reserve(target, ENDPOINT)
    uid = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: uid + 1)
    with pytest.raises(ValueError, match="owned by you"):
        state.load(target)


def test_self_referencing_link_gets_safe_repair_hint(tmp_path):
    target = Target("sandbox", "default", tmp_path)
    state.reserve(target, ENDPOINT)
    lock = target.path("transition.lock")
    lock.symlink_to(lock)
    with pytest.raises(ValueError, match="0600"):
        state.load(target)


@pytest.mark.parametrize(("suffix", "limit"), [("owner.json", 16384), ("kind.yaml", 65536)])
def test_legacy_bytes_remain_readable_only_within_private_limits(tmp_path, suffix, limit):
    target = Target("sandbox", "default", tmp_path)
    expected = state.reserve(target, ENDPOINT)
    path = target.path(suffix)
    original = path.read_bytes()
    if suffix == "owner.json":
        path.write_bytes(original.decode().encode("utf-16"))
        assert state.load(target) == expected
    for size in (limit - 1, limit, limit + 1):
        data = original.ljust(size, b" ")
        path.write_bytes(data)
        if size > limit:
            with pytest.raises(ValueError, match="bounded"):
                state.load(target)
        else:
            assert state.load(target) == expected
        assert path.read_bytes() == data
