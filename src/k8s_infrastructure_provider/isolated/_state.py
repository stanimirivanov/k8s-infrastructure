"""Maintain private ownership records for local consumer targets."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .. import records  # noqa: TID252  Use selected archive custody rules.
from ._owner import OwnerFiles
from ._profile import Profiles, Target


def read_bounded(path: Path, maximum: int = 65536) -> str:
    """Read a bounded state file with safe diagnostics."""
    stat = path.lstat()
    if not path.is_file() or path.is_symlink() or stat.st_size > maximum:
        raise ValueError("Expected bounded ordinary consumer state")
    with path.open("rb") as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("Expected bounded ordinary consumer state")
    return data.decode("utf-8")


@dataclass
class State:
    """Check transition ownership before reading or reserving any private files."""

    profiles: Profiles
    reject_pending: Callable[[Target], None]

    def reserve(self, target: Target, endpoint: str) -> dict[str, Any]:
        """Reserve exclusive private files before creating the target."""
        self.reject_pending(target)
        paths = [target.path(suffix) for suffix in ("owner.json", "kind.yaml", "kubeconfig")]
        if any(path.exists() for path in paths):
            raise ValueError("Consumer state exists; refusing replacement or implicit adoption")
        target.directory.mkdir(mode=0o700, exist_ok=True)
        # An empty directory may be left by an interrupted parent sync.
        records.sync_directory(target.state_root)
        record: dict[str, Any] = {
            **self.profiles.identity(target),
            "nonce": str(uuid.uuid4()),
            "endpoint": endpoint,
            "phase": "creating",
            "nodeIds": {},
            "incarnation": None,
        }
        # Reserve the record first so interruptions leave partial evidence.
        for path, text in [
            (paths[0], json.dumps(record, sort_keys=True)),
            (paths[1], yaml.safe_dump(self.profiles.configuration(target))),
            (paths[2], ""),
        ]:
            records.create_private(path, text.encode())
            records.sync_directory(path.parent)
        return record

    def load(self, target: Target, *, final_cleanup: bool = False) -> dict[str, Any]:
        """Require matching configuration until confirmed deletion has removed it."""
        self.reject_pending(target)
        return OwnerFiles(
            target.path,
            records.read_private,
            self.profiles.identity(target),
            self.profiles.configuration(target),
        ).load(final_cleanup=final_cleanup)

    def require_current(self, target: Target, expected: dict[str, Any]) -> None:
        """Refuse a stale phase or identity, including changes under the same nonce."""
        if self.load(target) != expected:
            raise ValueError("Ownership changed during operation; inspect retained state")

    def save(
        self, target: Target, record: dict[str, Any], *, expected: dict[str, Any] | None = None
    ) -> None:
        """Replace the exact owner record atomically on its filesystem."""
        path = target.path("owner.json")
        current = self.load(target)
        if current["nonce"] != record["nonce"]:
            raise ValueError("Consumer creation identity changed")
        descriptor, temporary = tempfile.mkstemp(prefix=f"{target.name}.", dir=target.directory)
        pending = Path(temporary)
        created = os.fstat(descriptor)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(record, handle, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            self.require_current(target, current if expected is None else expected)
            if not os.path.samestat(created, records.private(pending)):
                raise ValueError("Temporary owner changed; inspect retained state")
            os.replace(pending, path)
        except BaseException:
            with suppress(FileNotFoundError):
                if os.path.samestat(created, pending.lstat()):
                    pending.unlink()
            raise
        records.sync_directory(path.parent)
