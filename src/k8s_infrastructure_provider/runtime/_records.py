"""Preserve the exact journal bytes shared by rehearsal and transition receipts."""

import hashlib
import json
import os
from pathlib import Path

__all__ = ["digest", "encoded", "sync_directory"]


def encoded(value: object) -> bytes:
    """Encode canonical journal and owner bytes."""
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def digest(data: bytes) -> str:
    """Hash the exact input bytes."""
    return hashlib.sha256(data).hexdigest()


def sync_directory(path: Path) -> None:
    """Make an atomic publication durable."""
    directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
