"""Operator-visible isolated state custody on a real temporary filesystem."""

import json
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


def snapshot(directory):
    return {
        p.name: (p.stat().st_ino, p.stat().st_mode, p.read_bytes()) for p in directory.iterdir()
    }


def interrupt_write(monkeypatch, fault, index):
    """Count only newly created files, leaving ownership reads on real descriptors."""
    from unittest.mock import Mock

    original_open, fdopen, sync = os.open, os.fdopen, os.fsync
    created = 0

    def stop(point):
        if created == index and point == fault:
            raise OSError("interrupted")

    def open_file(path, flags, *args, **kwargs):
        nonlocal created
        if flags & os.O_CREAT:
            created += 1
            stop("create")
        return original_open(path, flags, *args, **kwargs)

    def stream(fd, mode, *args, **kwargs):
        handle = fdopen(fd, mode, *args, **kwargs)
        if "w" in mode and created == index and fault in {"write", "flush"}:
            wrapped = Mock(wraps=handle)
            getattr(wrapped, fault).side_effect = OSError("interrupted")
            wrapped.__enter__ = Mock(return_value=wrapped)
            wrapped.__exit__ = handle.__exit__
            return wrapped
        return handle

    def persist(fd):
        import stat

        stop("directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        sync(fd)

    monkeypatch.setattr(os, "open", open_file)
    monkeypatch.setattr(os, "fdopen", stream)
    monkeypatch.setattr(os, "fsync", persist)


@pytest.mark.parametrize("index", [1, 2, 3])
@pytest.mark.parametrize("fault", ["create", "write", "flush", "file", "directory"])
def test_failed_reservation_keeps_only_the_interrupted_prefix(tmp_path, monkeypatch, index, fault):
    target = Target("sandbox", "default", tmp_path)
    names = [target.path(s).name for s in ("owner.json", "kind.yaml", "kubeconfig")]
    with monkeypatch.context() as faults:
        interrupt_write(faults, fault, index)
        with pytest.raises(OSError, match="interrupted"), target.mutation():
            state.reserve(target, ENDPOINT)
    retained = snapshot(target.directory)
    assert set(retained) == set(names[: index - (fault == "create")])
    assert all(mode & 0o777 == 0o600 for _, mode, _ in retained.values())
    if index > 1:
        assert state.profiles.identity(target).items() <= json.loads(retained[names[0]][2]).items()
    if index > 2:
        assert state.load(target)["phase"] == "creating"
    with target.mutation():
        if retained:
            with pytest.raises(ValueError, match="refusing replacement"):
                state.reserve(target, ENDPOINT)
            assert snapshot(target.directory) == retained
        else:
            assert state.reserve(target, ENDPOINT) == state.load(target)


@pytest.mark.parametrize("fault", ["create", "write", "flush", "file"])
def test_failed_temporary_write_keeps_original_and_unrelated_files(tmp_path, monkeypatch, fault):
    target = Target("sandbox", "default", tmp_path)
    original = state.reserve(target, ENDPOINT)
    (target.directory / f"{target.name}.unrelated").touch(mode=0o600)
    before = snapshot(target.directory)
    with monkeypatch.context() as faults:
        interrupt_write(faults, fault, 1)
        with pytest.raises(OSError, match="interrupted"), target.mutation():
            state.save(target, original | {"phase": "partial"}, expected=original)
    assert snapshot(target.directory) == before
    with target.mutation():
        assert state.load(target) == original
        assert snapshot(target.directory) == before


@pytest.mark.parametrize("change", [{"phase": "partial"}, {"endpoint": "unix:///other"}])
def test_same_nonce_change_before_replace_survives_reentry(tmp_path, monkeypatch, change):
    target = Target("sandbox", "default", tmp_path)
    original = state.reserve(target, ENDPOINT)
    owner = target.path("owner.json")
    changed = original | change
    sync = os.fsync

    def change_owner(fd):
        sync(fd)
        owner.write_text(json.dumps(changed))

    with monkeypatch.context() as faults:
        faults.setattr(os, "fsync", change_owner)
        with pytest.raises(ValueError, match="Ownership changed"), target.mutation():
            state.save(target, original | {"phase": "ready"}, expected=original)
    with target.mutation():
        assert state.load(target) == changed
        assert len(list(target.directory.iterdir())) == 3


def test_reused_temporary_name_is_never_cleaned_up_after_replace(tmp_path, monkeypatch):
    target = Target("sandbox", "default", tmp_path)
    original = state.reserve(target, ENDPOINT)
    replace = os.replace
    reused = []

    def publish(source, destination):
        replace(source, destination)
        source.touch(mode=0o600)
        reused.append(source)

    monkeypatch.setattr(os, "replace", publish)
    with target.mutation():
        state.save(target, original | {"phase": "partial"}, expected=original)
    assert reused[0].exists()


def test_swapped_temporary_is_neither_published_nor_removed(tmp_path, monkeypatch):
    target = Target("sandbox", "default", tmp_path)
    original = state.reserve(target, ENDPOINT)
    before = snapshot(target.directory)
    sync = os.fsync

    def swap(fd):
        sync(fd)
        pending = next(p for p in target.directory.iterdir() if p.name not in before)
        pending.unlink()
        pending.touch(mode=0o600)
        pending.write_bytes(b"other writer")

    monkeypatch.setattr(os, "fsync", swap)
    with pytest.raises(ValueError, match="Temporary owner changed"), target.mutation():
        state.save(target, original | {"phase": "partial"}, expected=original)
    after = snapshot(target.directory)
    assert before.items() <= after.items()
    assert [data for name, (_, _, data) in after.items() if name not in before] == [b"other writer"]
