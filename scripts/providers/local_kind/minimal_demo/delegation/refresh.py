"""Read verdicts through the Operations-approved local refresh handoff."""

import json
import os
import re
import socket
import stat
import struct
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

HANDOFF_ROOT = Path("/run/registered-kind/delegation-refresh")
TARGET_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*/[a-z0-9]+(?:-[a-z0-9]+)*")
DIGEST_PATTERN = re.compile(r"[a-f0-9]{64}")
CLUSTER_UID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,127}")
UTC_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z")
CURRENT_FIELDS = {"version", "target", "kubeSystemUid"}
BINDING_FIELDS = CURRENT_FIELDS | {"attemptDigest"}
VERDICT_FIELDS = BINDING_FIELDS | {"execution", "projection"}
EXECUTION_REASONS = {
    "in-progress": {"job-running"},
    "exited-zero": {"job-terminal"},
    "exited-nonzero": {"job-terminal"},
    "unresolved": {"job-unverified", "job-timeout", "job-unavailable"},
}
PROJECTION_REASONS = {
    "verified": {"projection-verified"},
    "unresolved": {
        "credential-unavailable",
        "job-unverified",
        "projection-pending",
        "projection-reply-mismatch",
        "projection-timeout",
        "projection-unavailable",
        "projection-unverified",
    },
}
MAX_DOCUMENT = 8192
# Reserve a second under the launcher's watchdog to read retained evidence,
# recheck the published identity, and return a verdict.
ENDPOINT_SECONDS = 14


class InvalidEvidence(ValueError):
    """Reject evidence whose provenance, identity or shape cannot be verified."""


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record: dict[str, object] = {}
    for key, value in pairs:
        if key in record:
            raise InvalidEvidence()
        record[key] = value
    return record


def _decode(data: bytes, fields: set[str]) -> dict:
    try:
        record = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise InvalidEvidence() from error
    if (
        len(data) > MAX_DOCUMENT
        or not isinstance(record, dict)
        or record.keys() != fields
        or type(record.get("version")) is not int
        or record["version"] != 1
    ):
        raise InvalidEvidence()
    return record


@contextmanager
def _trusted_parent(path: Path, owners: set[int]) -> Iterator[int]:
    """Resolve real directories and retain the parent for the leaf lookup."""
    flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open("/", flags)
    try:
        for component in path.parts[1:-1]:
            child = os.open(component, flags, dir_fd=directory)
            os.close(directory)
            directory = child
            info = os.fstat(directory)
            # A root-owned sticky ancestor such as /tmp cannot have its
            # trusted child entry renamed or removed by another user.
            sticky = info.st_uid == 0 and info.st_mode & stat.S_ISVTX
            if info.st_uid not in owners or (info.st_mode & 0o022 and not sticky):
                raise InvalidEvidence()
        yield directory
    finally:
        os.close(directory)


def _read_protected(path: Path, owners: set[int]) -> bytes:
    with _trusted_parent(path, owners) as directory:
        descriptor = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid not in owners
                or info.st_mode & 0o027
                or info.st_nlink != 1
                or info.st_size > MAX_DOCUMENT
            ):
                raise InvalidEvidence()
            return stream.read(MAX_DOCUMENT + 1)


def _read_record(path: Path, owners: set[int], fields: set[str]) -> dict:
    return _decode(_read_protected(path, owners), fields)


def _approved_path(value: object) -> Path:
    if not isinstance(value, str) or "\0" in value or not value.startswith("/"):
        raise InvalidEvidence()
    path = Path(value)
    if len(path.parts) < 2 or path.anchor != "/" or ".." in path.parts or str(path) != value:
        raise InvalidEvidence()
    return path


def _linux_uid(value: object) -> bool:
    return type(value) is int and 0 < value < 2**32 - 1


def _handoff(target: str, attempt: str) -> dict:
    directory = HANDOFF_ROOT / target
    try:
        current = _read_record(directory / "current.json", {0}, CURRENT_FIELDS)
        handoff = _read_record(
            directory / f"{attempt}.json",
            {0},
            BINDING_FIELDS | {"operatorUid", "serviceUid", "socket", "receipt"},
        )
        cluster_uid = current["kubeSystemUid"]
        if (
            current["target"] != target
            or not isinstance(cluster_uid, str)
            or not CLUSTER_UID_PATTERN.fullmatch(cluster_uid)
            or handoff["target"] != target
            or handoff["kubeSystemUid"] != cluster_uid
            or handoff["attemptDigest"] != attempt
            or not _linux_uid(handoff["operatorUid"])
            or not _linux_uid(handoff["serviceUid"])
            or handoff["operatorUid"] != os.geteuid()
            or handoff["operatorUid"] != os.getuid()
            or handoff["operatorUid"] == handoff["serviceUid"]
        ):
            raise InvalidEvidence()
        for key in ("socket", "receipt"):
            handoff[key] = _approved_path(handoff[key])
    except (InvalidEvidence, OSError) as error:
        raise InvalidEvidence(
            "Operations refresh handoff is missing, untrusted or mismatched."
        ) from error
    return handoff


def _utc(value: object) -> bool:
    if not isinstance(value, str) or not UTC_PATTERN.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _verdict(value: object, reasons: dict[str, set[str]]) -> bool:
    if not isinstance(value, dict) or value.keys() != {"verdict", "reason", "observedAt"}:
        return False
    verdict, reason, observed = value["verdict"], value["reason"], value["observedAt"]
    return (
        isinstance(verdict, str)
        and isinstance(reason, str)
        and reason in reasons.get(verdict, set())
        and (_utc(observed) or (verdict == "unresolved" and observed is None))
    )


def _verified(record: dict, binding: dict) -> bool:
    return (
        all(record[key] == value for key, value in binding.items())
        and _verdict(record["execution"], EXECUTION_REASONS)
        and _verdict(record["projection"], PROJECTION_REASONS)
    )


def _receipt(handoff: dict, binding: dict) -> dict | None:
    try:
        record = _read_record(
            handoff["receipt"], {0, handoff["serviceUid"]}, VERDICT_FIELDS | {"withdrawnAt"}
        )
        withdrawal = record["withdrawnAt"]
        if _verified(record, binding) and (withdrawal is None or _utc(withdrawal)):
            return record
    except (InvalidEvidence, OSError):
        pass
    return None


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError()
    return remaining


def _request(connection: socket.socket, binding: dict, deadline: float) -> dict:
    remaining = _remaining(deadline)
    connection.settimeout(remaining)
    request = {**binding, "budgetMs": int(remaining * 1000)}
    connection.sendall(json.dumps(request).encode() + b"\n")
    data = bytearray()
    while len(data) <= MAX_DOCUMENT:
        connection.settimeout(_remaining(deadline))
        chunk = connection.recv(MAX_DOCUMENT + 1 - len(data))
        if not chunk:
            raise ConnectionAbortedError()
        data.extend(chunk)
        if b"\n" in chunk:
            if data.count(b"\n") != 1 or not data.endswith(b"\n"):
                raise InvalidEvidence()
            return _decode(bytes(data[:-1]), VERDICT_FIELDS | {"custody"})
    raise InvalidEvidence()


@contextmanager
def _connect(handoff: dict, deadline: float) -> Iterator[socket.socket]:
    approved_uid = handoff["serviceUid"]
    path = handoff["socket"]
    with (
        _trusted_parent(path, {0, approved_uid}) as directory,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection,
    ):
        info = os.stat(path.name, follow_symlinks=False, dir_fd=directory)
        if (
            not stat.S_ISSOCK(info.st_mode)
            or info.st_uid not in {0, approved_uid}
            or info.st_mode & 0o007
        ):
            raise InvalidEvidence()
        connection.settimeout(_remaining(deadline))
        # Anchor connect to the vetted directory. Peer credentials verify
        # the accepting service even if it replaced its socket meanwhile.
        connection.connect(f"/proc/self/fd/{directory}/{path.name}")
        credentials = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        _, peer_uid, _ = struct.unpack("iII", credentials)
        if peer_uid != approved_uid:
            raise InvalidEvidence()
        yield connection


def _live(handoff: dict, binding: dict, deadline: float) -> dict | None:
    try:
        with _connect(handoff, deadline) as connection:
            try:
                reply = _request(connection, binding, deadline)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                return None
            if not _verified(reply, binding) or reply["custody"] not in (
                "recorded",
                "write-failed",
            ):
                raise InvalidEvidence()
            return reply
    except (FileNotFoundError, ConnectionRefusedError, TimeoutError):
        return None
    except (InvalidEvidence, OSError) as error:
        raise InvalidEvidence(
            "Refresh endpoint is untrusted or returned mismatched evidence."
        ) from error


def _unresolved(reason: str) -> dict:
    return {"verdict": "unresolved", "reason": reason, "observedAt": None}


def _refresh(target: str, attempt: str, deadline: float) -> dict:
    handoff = _handoff(target, attempt)
    binding = {key: handoff[key] for key in sorted(BINDING_FIELDS)}
    retained = _receipt(handoff, binding)
    live = None
    if not retained or not retained["withdrawnAt"]:
        live = _live(handoff, binding, deadline)
        retained = _receipt(handoff, binding)

    if _handoff(target, attempt) != handoff:
        raise InvalidEvidence("Operations refresh handoff changed during observation.")
    if retained and retained["withdrawnAt"]:
        return {
            **binding,
            "execution": retained["execution"],
            "projection": _unresolved("observation-withdrawn"),
            "observation": "withdrawn",
            "withdrawnAt": retained["withdrawnAt"],
        }
    if live:
        return {**live, "observation": "live"}
    return {
        **binding,
        "execution": retained["execution"]
        if retained
        else _unresolved("execution-evidence-unavailable"),
        "projection": _unresolved("endpoint-unavailable"),
        "observation": "unavailable",
    }


def main(arguments: list[str]) -> int:
    """Refresh the exact registered attempt and write credential-free verdicts."""
    deadline = time.monotonic() + ENDPOINT_SECONDS
    if (
        len(arguments) != 2
        or not TARGET_PATTERN.fullmatch(arguments[0])
        or not DIGEST_PATTERN.fullmatch(arguments[1])
    ):
        print("Select an explicit owner/target key and reviewed attempt SHA256.", file=sys.stderr)
        return 2
    try:
        target, attempt = arguments
        result = _refresh(target, attempt, deadline)
    except InvalidEvidence as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0
