"""Maintain private ownership records for local consumer targets."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

import yaml

from src.k8s_infrastructure_provider.isolated import OwnerFiles

from .profile import Target, configuration, identity

FIELDS = OwnerFiles.fields
PHASES = OwnerFiles.phases


def read_bounded(path: Path, maximum: int = 65536) -> str:
    """Read a bounded state file with safe diagnostics."""
    stat = path.lstat()
    if not path.is_file() or path.is_symlink() or stat.st_size > maximum:
        raise ValueError("Expected bounded ordinary consumer state")
    return path.read_text(encoding="utf-8")


def reserve(target: Target, endpoint: str) -> dict[str, Any]:
    """Reserve exclusive private files before creating the target."""
    from .transition.state import reject_pending

    reject_pending(target)
    paths = [target.path(suffix) for suffix in ("owner.json", "kind.yaml", "kubeconfig")]
    if any(path.exists() for path in paths):
        raise ValueError("Consumer state exists; refusing replacement or implicit adoption")
    target.directory.mkdir(mode=0o700, exist_ok=True)
    record = {
        **identity(target),
        "nonce": str(uuid.uuid4()),
        "endpoint": endpoint,
        "phase": "creating",
        "nodeIds": {},
        "incarnation": None,
    }
    # Reserve the record first so interruptions leave partial evidence.
    for path, text in [
        (paths[0], json.dumps(record, sort_keys=True)),
        (paths[1], yaml.safe_dump(configuration(target))),
        (paths[2], ""),
    ]:
        with path.open("x", encoding="utf-8") as handle:
            path.chmod(0o600)
            handle.write(text)
    return record


def load(target: Target, *, final_cleanup: bool = False) -> dict[str, Any]:
    """Require matching configuration until confirmed deletion has removed it."""
    from .transition.state import reject_pending

    reject_pending(target)
    return OwnerFiles(target.path, read_bounded, identity(target), configuration(target)).load(
        final_cleanup=final_cleanup
    )


def save(target: Target, record: dict[str, Any]) -> None:
    """Replace the exact owner record atomically on its filesystem."""
    path = target.path("owner.json")
    current = load(target)
    if current["nonce"] != record["nonce"]:
        raise ValueError("Consumer creation identity changed")
    descriptor, temporary = tempfile.mkstemp(prefix=f"{target.name}.", dir=target.directory)
    pending = Path(temporary)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(record, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)
