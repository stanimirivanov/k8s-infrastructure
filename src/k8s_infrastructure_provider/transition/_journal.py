"""Manage the private transition journal and target lock."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from dataclasses import replace as evolve
from pathlib import Path

from .. import records  # noqa: TID252  Preserve v1 journal bytes.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ._review import FORMAT, PHASES, PREDECESSOR, ROLES, STAGES, Document, Review, digest, encoded


def read(path: Path, maximum: int = 131072) -> bytes:
    """Read a bounded private file without exposing its contents."""
    metadata = path.lstat()
    if not path.is_file() or path.is_symlink() or metadata.st_size > maximum:
        raise ValueError("Expected bounded ordinary private transition state")
    with path.open("rb") as handle:
        data = handle.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("Private transition state grew during bounded read")
    return data


sync_directory = records.sync_directory


def exists(path: Path) -> bool:
    """Include dangling paths when refusing existing history."""
    return os.path.lexists(path)


def exclusive(path: Path, data: bytes) -> None:
    """Reserve new, durable private state without overwriting existing bytes."""
    if len(data) > 131072:
        raise ValueError("Private transition state exceeds the bounded size")
    with path.open("xb") as handle:
        path.chmod(0o600)
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    sync_directory(path.parent)


def replace(path: Path, data: bytes, expected: str) -> None:
    """Replace a private file atomically after matching its hash."""
    if len(data) > 131072:
        raise ValueError("Private transition state exceeds the bounded size")
    if digest(read(path)) != expected:
        raise ValueError("Private state changed before guarded replacement")
    descriptor, name = tempfile.mkstemp(prefix=f"{path.name}.", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if digest(read(path)) != expected:
            raise ValueError("Private state changed during guarded replacement")
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _check_history(value: Document) -> None:
    if (
        digest(value["predecessorOwner"].encode()) != value["predecessorOwnerHash"]
        or any(
            not isinstance(h, str) or not re.fullmatch("[a-f0-9]{64}", h)
            for h in (
                value["kindHash"],
                value["kubeconfigHash"],
                *value["desiredHashes"].values(),
                *value["repairBackupHashes"].values(),
            )
        )
        or (
            value["phase"] in {"finalizing", "complete"}
            and any(stage != "verified" for stage in value["stages"].values())
        )
        or (
            value["phase"] in {"prepared", "backups"}
            and any(stage != "pending" for stage in value["stages"].values())
        )
    ):
        raise ValueError("Transition journal phase or preserved hashes are inconsistent")


@dataclass
class Journal:
    """Share the exact v1 history and ordinary lifecycle fence."""

    review: Review
    read = staticmethod(read)
    exists = staticmethod(exists)
    exclusive = staticmethod(exclusive)
    replace = staticmethod(replace)

    def successor_owner(self, target: Target, journal: Document) -> Document:
        """Derive the same owner for lifecycle checks, finalization and recovery."""
        successor = self.review.request_successor(target, journal["request"])
        return {
            **json.loads(journal["predecessorOwner"]),
            **self.review.profiles.identity(successor),
        }

    def reject_pending(self, target: Target) -> None:
        """Fence ordinary lifecycle during an unfinished transition."""
        path = target.path("transition.json")
        if not self.exists(path):
            return
        value = json.loads(self.read(path))
        if (
            not isinstance(value, dict)
            or value.get("format") != FORMAT
            or value.get("phase") != "complete"
        ):
            raise ValueError(
                "Retained profile transition is unfinished; explicit recovery required"
            )

        predecessor = evolve(target, profile=PREDECESSOR)
        try:
            journal = self.load(predecessor, value["request"])
        except (ValueError, TypeError, KeyError):
            raise ValueError(
                "Completed transition journal is malformed; inspect private state"
            ) from None
        expected = self.successor_owner(predecessor, journal)
        current = json.loads(self.read(target.path("owner.json")))
        # Permit the phase change from ordinary deletion while matching
        # the original successor owner against retained history.
        current["phase"] = expected["phase"]
        if current != expected:
            raise ValueError("Completed transition no longer binds the original successor owner")

    @contextmanager
    def locked(self, target: Target, *, create: bool = True, fresh: bool = False) -> Iterator[None]:
        """Hold the OS lock and retain its file for later recovery."""
        import fcntl

        path = target.path("transition.lock")
        if not path.parent.is_dir():
            raise ValueError("Transition requires an existing private ownership directory")
        if fresh:
            self.exclusive(path, b"0")
        elif not self.exists(path):
            if not create or self.exists(target.path("transition.json")):
                raise ValueError("Transition journal has no original lock file")
            with suppress(FileExistsError):
                self.exclusive(path, b"0")
        if not path.is_file() or path.stat().st_size != 1:
            raise ValueError("Unexpected transition lock file")
        with path.open("r+b") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise ValueError("Another transition operation holds the target lock") from None
            try:
                if handle.read(1) != b"0":
                    raise ValueError("Unexpected transition lock file")
                if not os.path.samestat(path.stat(), os.fstat(handle.fileno())):
                    raise ValueError("Unexpected transition lock file")
                handle.seek(0)
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def load(self, target: Target, request: Document) -> Document:
        """Load the journal bound to the exact reviewed request."""
        value: Document = json.loads(self.read(target.path("transition.json")))
        required = {
            "format",
            "request",
            "requestHash",
            "phase",
            "stages",
            "predecessorOwner",
            "predecessorOwnerHash",
            "kindHash",
            "kubeconfigHash",
            "foundation",
            "desiredHashes",
            "repairBackupHashes",
        }
        if (
            not isinstance(value, dict)
            or set(value) != required
            or value["format"] != FORMAT
            or value["phase"] not in PHASES
            or value["request"] != request
            or value["requestHash"]
            != digest(encoded(self.review.validate_request(target, request)))
            or not isinstance(value["predecessorOwner"], str)
            or any(
                not isinstance(value[key], dict) or set(value[key]) != set(ROLES)
                for key in ("stages", "desiredHashes", "repairBackupHashes")
            )
            or any(s not in STAGES for s in value["stages"].values())
        ):
            raise ValueError("Transition journal does not match reviewed operation")

        _check_history(value)
        return value

    def save(self, target: Target, journal: Document) -> None:
        """Publish the next intention only over the same operation."""
        path = target.path("transition.json")
        before = self.read(path)
        current = json.loads(before)
        if current["requestHash"] != journal["requestHash"]:
            raise ValueError("Transition operation changed")
        self.replace(path, encoded(journal), digest(before))

    def stage(self, target: Target, journal: Document, role: str, stage: str) -> None:
        """Advance one role durably before attempting its next effect."""
        journal["stages"][role] = stage
        self.save(target, journal)
