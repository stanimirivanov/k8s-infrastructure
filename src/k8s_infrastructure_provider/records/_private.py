"""Validate custody of provider records on local Linux filesystems."""

import os
import stat
from pathlib import Path


def private(path: Path, *, directory: bool = False) -> os.stat_result:
    """Require a canonical, owned, private directory or unshared file."""
    metadata = path.lstat()
    expected = stat.S_IFDIR | 0o700 if directory else stat.S_IFREG | 0o600
    if (
        metadata.st_mode != expected
        or metadata.st_uid != os.geteuid()
        or path.resolve() != path
        or (not directory and metadata.st_nlink != 1)
    ):
        raise ValueError(
            "Use a canonical, private directory owned by you with mode 0700."
            if directory
            else "Use a dedicated mode-0600 file owned by you."
        )
    return metadata


def read_private(path: Path, maximum: int = 131072) -> bytes:
    """Bind the bounded read to the checked file, even if its name is reused."""
    private(path.parent, directory=True)
    before = private(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ValueError("Private file changed while opening; inspect retained state")
        data = stream.read(maximum + 1)
        if len(data) > maximum:
            raise ValueError("Expected bounded ordinary private state")
        if not os.path.samestat(before, private(path)):
            raise ValueError("Private file changed while reading; inspect retained state")
        return data


def create_private(path: Path, data: bytes) -> None:
    """Reserve a new file without ever changing permissions through a path."""
    private(path.parent, directory=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, 0o600), "wb") as stream:
        if not os.path.samestat(os.fstat(stream.fileno()), private(path)):
            raise ValueError("Private file changed during creation; inspect retained state")
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
