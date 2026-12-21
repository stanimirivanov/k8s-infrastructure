"""Reserve the target and publish durable private checkpoints."""

from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ._inputs import Document
from ._plan import Plan
from ._process import SOURCE_BYTES, SOURCE_ENTRIES

JOURNAL_BYTES = 8 * 1024**2


@contextmanager
def cycle_lock(plan: Plan) -> Iterator[None]:
    """Prevent a second coordinator from collecting against the same target."""
    attempt = plan.attempt
    preparation, image_staging, failure = (
        plan.inputs.preparation,
        plan.inputs.images,
        plan.inputs.runtime,
    )
    preparation.verify_directory(attempt.target.state_root, attempt.directory_info)
    directory = image_staging.private_directory(attempt.target.directory)
    path = attempt.target.directory / f"{attempt.target.name}.argo-cycle.lock"
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
            or info.st_size != 0
        ):
            raise ValueError("Expected a private cycle lock")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise failure.Failure(
                {"category": "operation-in-progress", "phase": "cycle-lock"}
            ) from None
        preparation.verify_directory(attempt.target.directory, directory)
        yield
    finally:
        os.close(descriptor)


def verify_preparation_space(plan: Plan) -> None:
    """Check the existing physical account before reserving cycle files."""
    preparation, image_staging, failure = (
        plan.inputs.preparation,
        plan.inputs.images,
        plan.inputs.runtime,
    )
    target = plan.attempt.target
    preparation.verify_directory(target.state_root, plan.attempt.directory_info)
    info = image_staging.private_directory(target.directory)
    fd = os.open(target.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if not os.path.samestat(info, os.fstat(fd)):
            raise failure.IdentityMismatch("Private cycle directory changed")
        space = os.fstatvfs(fd)
        # Allow block rounding for the source tree, Git index, lock and
        # retained native files as well as both copies of the cycle journal.
        block = max(64 * 1024, space.f_bsize, space.f_frsize)
        overhead = 8 * 1024**2 + (SOURCE_ENTRIES + 64) * block
        plan.inputs.peaks.preparation_account(
            target.directory,
            fd,
            plan.attempt.request,
            plan.evidence["hostId"],
            plan.attempt.cold,
            additional_bytes=SOURCE_BYTES + 2 * JOURNAL_BYTES + overhead,
        )
    finally:
        os.close(fd)


def checkpoint(path: Path, record: Document) -> None:
    """Durably replace the bounded journal with an interruptible write."""
    payload = json.dumps(record).encode("utf-8")
    if len(payload) > JOURNAL_BYTES:
        raise ValueError("Cycle journal exceeds its byte bound")
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    pending = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        pending.unlink(missing_ok=True)
