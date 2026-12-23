"""Preserve the exact journal bytes shared by rehearsal and transition receipts."""

import hashlib
import json
import os
from pathlib import Path
from typing import Any


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated JSON object name.")
    return result


def decode_json(source: str | bytes) -> Any:
    """Decode JSON, raising ValueError for repeated names in any object."""
    return json.loads(source, object_pairs_hook=_unique)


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
