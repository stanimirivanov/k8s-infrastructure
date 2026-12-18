"""Store only private slices and reconstruct the exact redacted receipt."""

import hashlib
import json
import os
import re
import stat
from pathlib import Path

from ._projection import verify_capture
from ._scope import (
    MAX_LOG_BYTES,
    MAX_SLICE_BYTES,
    NATIVE_CAPTURE,
    AuditScope,
    Document,
    audit_scope,
)
from ._source import AUDIT_FILE, Client, NativeSource, Target


def read_private(path: Path, limit: int) -> bytes:
    """Read one bounded, dedicated Operations-owned file without redirection."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
        ):
            raise ValueError("Audit evidence requires a dedicated private file")
        data = stream.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError("Private audit evidence is empty or exceeds its bound")
    return data


def approved_scope(approved_policy: Path) -> tuple[AuditScope, str]:
    """Resolve the approved native audit scope and hash its exact bytes."""
    policy = read_private(approved_policy, 65536)
    return audit_scope(json.loads(policy)), hashlib.sha256(policy).hexdigest()


def receipt(scope: AuditScope, digest: str, native: Document, summary: Document) -> Document:
    """Use one receipt shape for witness and replay."""
    return {
        **summary,
        "policySha256": digest,
        "nativeLog": native,
        "scope": scope.receipt(),
        "fixturesRemoved": True,
    }


def _native_log(node: str, server: str, identity: str, start: int, data: bytes) -> Document:
    """Record the exact half-open byte range and its private digest."""
    return {
        "privateSlice": NATIVE_CAPTURE,
        "controlPlaneId": node,
        "apiServerUid": server,
        "path": AUDIT_FILE,
        "fileIdentity": identity,
        "startByte": start,
        "endByte": start + len(data),
        "sliceSha256": hashlib.sha256(data).hexdigest(),
        "auditFailuresObserved": 0,
        "rotationDuringCapture": False,
    }


def collect[T: Target, C: Client](
    source: NativeSource[T, C], target: T, approved_policy: Path, audit: Document, destination: Path
) -> None:
    """Copy the exact native witness after verifying the private receipt."""
    scope, digest = approved_scope(approved_policy)
    if (
        audit.get("policySha256") != digest
        or audit.get("scope") != scope.receipt()
        or audit.get("fixturesRemoved") is not True
    ):
        raise ValueError("Retained audit scope differs from the reviewed policy")
    native_log = audit.get("nativeLog")
    job = audit.get("jobCreate")
    if (
        not isinstance(native_log, dict)
        or not isinstance(job, dict)
        or not isinstance(job.get("jobUid"), str)
    ):
        raise ValueError("Retained native audit proof differs from its summary")
    node = source.control_plane(target)
    if native_log.get("controlPlaneId") != node:
        raise ValueError("Retained audit control plane identity differs")
    server = source.check_apiserver(target, node, digest)
    data = read_private(target.directory / NATIVE_CAPTURE, MAX_SLICE_BYTES)
    start, end, identity = (native_log.get(key) for key in ("startByte", "endByte", "fileIdentity"))
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= start < end <= MAX_LOG_BYTES
        or not isinstance(identity, str)
        or not re.fullmatch(r"[0-9]+:[0-9]+", identity)
    ):
        raise ValueError("Retained native audit size or digest differs")
    expected_log = _native_log(node, server, identity, start, data)
    if native_log != expected_log:
        raise ValueError("Retained native audit size or digest differs")
    summary = verify_capture(data, scope, job["jobUid"])
    expected = receipt(scope, digest, expected_log, summary)
    if json.dumps(audit, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("Retained native audit proof differs from its summary")
    if source.check_apiserver(target, node, digest) != server:
        raise ValueError("Retained audit API server identity differs")
    source.save(destination / NATIVE_CAPTURE, data)
