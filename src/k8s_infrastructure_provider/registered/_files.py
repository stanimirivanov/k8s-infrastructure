"""Protect registered state and publish durable evidence on local Linux filesystems."""

import fcntl
import json
import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from typing import Any


class Refusal(ValueError):
    """Report a safe registered-target diagnostic."""


def private(path: Path, *, directory: bool = False) -> os.stat_result:
    """Require a canonical, owned, private directory or unshared file."""
    metadata = path.lstat()
    expected = stat.S_IFDIR | 0o700 if directory else stat.S_IFREG | 0o600
    if (
        path.resolve() != path
        or metadata.st_uid != os.geteuid()
        or metadata.st_mode != expected
        or (not directory and metadata.st_nlink != 1)
    ):
        raise Refusal(
            "Use a canonical, private directory."
            if directory
            else "Use a dedicated mode-0600 file."
        )
    return metadata


def occupied(path: Path) -> bool:
    """Count even dangling links as occupied."""
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def mapping(raw: bytes) -> dict[str, Any]:
    """Accept exactly one JSON object."""
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise Refusal("Expected one JSON object.")
    return value


def read_receipt(path: Path) -> dict[str, Any]:
    """Read one private record without following redirected or shared files."""
    original = private(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not os.path.samestat(original, os.fstat(stream.fileno())):
            raise Refusal("Private file changed while opening.")
        limit = 64 * 1024 * 1024
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise Refusal("Private record exceeds 64 MiB.")
        return mapping(data)


def sync_directory(path: Path) -> None:
    """Commit a directory entry before reporting success."""
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_receipt(path: Path, data: bytes) -> None:
    """Publish exact nonempty bytes, including opaque destroy keys, under the caller's lock."""
    private(path.parent, directory=True)
    if occupied(path):
        private(path)
    if not data.strip():
        raise Refusal("Could not prepare the private operation record.")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, prefix=".record.") as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temporary.replace(path)
            sync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


@contextmanager
def locked(path: Path, label: str) -> Iterator[None]:
    """Hold a Bash-compatible lock for at most 15 seconds of acquisition time."""
    private(path.parent, directory=True)
    if occupied(path):
        private(path)
    fd = os.open(
        path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600
    )
    try:
        deadline = monotonic() + 15
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise Refusal(f"The {label} lock is busy.") from None
                sleep(min(0.05, remaining))
        if not os.path.samestat(os.fstat(fd), private(path)):
            raise Refusal("Lock path changed while waiting.")
        yield
    finally:
        os.close(fd)
