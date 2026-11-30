"""Record one launch window and receive readiness from its live observer."""

from __future__ import annotations

import json
import os
import re
import secrets
import select
import socket
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ... import runtime
from ...profile import RegisteredKindTarget
from ...state import read_bounded
from .. import network as minimal_network
from .policy import Operation

READINESS_FD = 7
ACTIVATION_ANNOTATION = "k8s-infrastructure.io/launch-activation"
INITIAL_EVENTS_END = "k8s.io/initial-events-end"
MAX_ACKNOWLEDGMENT = 8192
UTC_TIMESTAMP = re.compile(r"[0-9]{4}(?:-[0-9]{2}){2}T[0-9]{2}(?::[0-9]{2}){2}Z")


class UnresolvedSubmission(ValueError):
    """Activation may have admitted a CREATE whose Job is not visible yet."""


def receipt_path(target: RegisteredKindTarget, operation: Operation) -> Path:
    return target.directory / f"{target.name}.delegation-configure-{operation.launcher}.json"


def record(path: Path, receipt: dict) -> None:
    """Persist the private journal before any dependent cluster mutation."""
    minimal_network.save_receipt(path, receipt)
    descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def read(path: Path, identity: dict, duration: int) -> dict | None:
    """Read only the private journal of this exact attempt."""
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_uid != os.geteuid()
        or (stat.S_IMODE(metadata.st_mode) != 0o600)
    ):
        raise ValueError("Launch gate requires the original private attempt receipt")
    receipt = json.loads(read_bounded(path))
    if (
        not isinstance(receipt, dict)
        or any(receipt.get(key) != value for key, value in identity.items())
        or not isinstance(gate := receipt.get("launchGate"), dict)
        or type(gate.get("durationSeconds")) is not int
        or gate["durationSeconds"] != duration
    ):
        raise ValueError("Launch gate receipt differs from the reviewed attempt")
    return receipt


def new_receipt(identity: dict, duration: int) -> dict:
    return {**identity, "launchGate": {"durationSeconds": duration}, "outcome": "running"}


def reserve(path: Path, receipt: dict) -> None:
    """Reserve this attempt once so an interruption cannot restart its clock."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(descriptor)
    record(path, receipt)


def timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not UTC_TIMESTAMP.fullmatch(value):
        raise ValueError("Launch gate requires a Kubernetes UTC creation timestamp")
    return datetime.fromisoformat(value)


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def cutoff(observer_binding: dict, duration: int) -> str:
    return (
        (timestamp(observer_binding["creationTimestamp"]) + timedelta(seconds=duration))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def require_in_window(value: str) -> None:
    if datetime.now(UTC) >= timestamp(value):
        raise ValueError("Reviewed Job launch window is exhausted")


def resource_stamp(resource: dict) -> dict:
    """Extract the original identity and immutable server timestamp."""
    metadata = resource["metadata"]
    uid = metadata.get("uid")
    if not isinstance(uid, str) or not uid or metadata.get("deletionTimestamp"):
        raise ValueError("Launch gate requires an exact live resource UID")
    created = metadata.get("creationTimestamp")
    timestamp(created)
    return {"uid": uid, "creationTimestamp": created}


def connection(descriptor: int | None) -> socket.socket:
    """Duplicate an anonymous Unix socket connecting this preparation and observer."""
    peer = None
    try:
        if descriptor is not None and stat.S_ISSOCK(os.fstat(descriptor).st_mode):
            peer = socket.socket(fileno=os.dup(descriptor))
            if (
                peer.family == socket.AF_UNIX
                and peer.type == socket.SOCK_STREAM
                and peer.getsockname() == peer.getpeername() == ""
            ):
                peer.settimeout(0.25)
                require_live(peer)
                return peer
    except (OSError, ValueError):
        pass
    if peer is not None:
        peer.close()
    raise ValueError("A live readiness descriptor from the approved observer is required")


def require_live(peer: socket.socket) -> None:
    """Reject closure, queued second acknowledgments and socket errors."""
    status = select.poll()
    status.register(peer, select.POLLIN | select.POLLHUP | select.POLLERR | select.POLLRDHUP)
    if status.poll(0):
        raise ValueError("Live launch readiness channel disconnected or supplied unexpected data")


def _challenge(operation: Operation, incarnation: str, nonce: str) -> dict:
    return {
        "nonce": nonce,
        "incarnation": incarnation,
        "namespace": operation.namespace,
        "name": operation.name,
        "operationDigest": operation.digest,
        "observer": operation.observer,
    }


def _version(version: object) -> str:
    if (
        not isinstance(version, str)
        or version == "0"
        or not re.fullmatch(r"[a-zA-Z0-9._:-]{1,253}", version)
    ):
        raise ValueError("Launch readiness has an invalid resource version")
    return version


def verify_readiness(value: object, operation: Operation, incarnation: str) -> dict:
    """Check attempt identity and retain both Kubernetes watch cursor values."""
    try:
        if not isinstance(value, dict):
            raise ValueError
        nonce = value["nonce"]
        if not isinstance(nonce, str) or not re.fullmatch(r"[a-f0-9]{64}", nonce):
            raise ValueError
        expected = _challenge(operation, incarnation, nonce)
        if set(value) != {*expected, "emptyListResourceVersion", "initialBookmark"} or any(
            value[key] != member for key, member in expected.items()
        ):
            raise ValueError
        empty = _version(value["emptyListResourceVersion"])
        bookmark = value["initialBookmark"]
        metadata = bookmark["object"]["metadata"]
        initial = _version(metadata["resourceVersion"])
        if bookmark["type"] != "BOOKMARK" or metadata["annotations"][INITIAL_EVENTS_END] != "true":
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ValueError(
            "Launch readiness does not confirm the reviewed empty streaming list"
        ) from None
    return {
        **expected,
        "emptyListResourceVersion": empty,
        "initialBookmark": {
            "type": "BOOKMARK",
            "object": {
                "metadata": {
                    "resourceVersion": initial,
                    "annotations": {INITIAL_EVENTS_END: "true"},
                },
            },
        },
    }


def await_readiness(
    peer: socket.socket, operation: Operation, incarnation: str, close_at: str
) -> dict:
    """Consume one acknowledgment over this run's connected private channel."""
    challenge = _challenge(operation, incarnation, secrets.token_hex(32))
    require_in_window(close_at)
    try:
        peer.sendall(json.dumps(challenge).encode() + b"\n")
        received = bytearray()
        while b"\n" not in received and len(received) < MAX_ACKNOWLEDGMENT:
            require_in_window(close_at)
            runtime.remaining_timeout()
            try:
                chunk = peer.recv(MAX_ACKNOWLEDGMENT - len(received))
            except TimeoutError:
                continue
            if not chunk:
                break
            received.extend(chunk)
        payload, ending, extra = received.partition(b"\n")
        require_in_window(close_at)
        if not ending or extra:
            raise ValueError("Live launch readiness acknowledgment is missing or malformed")
        value = json.loads(payload)
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("Live launch readiness acknowledgment is missing or malformed") from None
    readiness = verify_readiness(value, operation, incarnation)
    if readiness["nonce"] != challenge["nonce"]:
        raise ValueError("Live launch readiness acknowledgment belongs to another preparation")
    require_live(peer)
    return readiness


def handoff(receipt: dict, *, ready: bool) -> dict:
    """Return only the handoff fields from the private gate journal."""
    gate = receipt["launchGate"]
    readiness = gate["readiness"]
    output = {
        **receipt,
        "launchGate": {
            "cutoff": gate["cutoff"],
            "emptyListResourceVersion": readiness["emptyListResourceVersion"],
            "initialBookmarkResourceVersion": readiness["initialBookmark"]["object"]["metadata"][
                "resourceVersion"
            ],
            "launcherBinding": gate["activation"],
            "handoffReady": ready,
            **({"jobUID": gate["jobUID"]} if "jobUID" in gate else {}),
        },
    }
    return output
