"""Observe bounded resource peaks on an explicitly selected disposable kind target."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from contextlib import ExitStack, nullcontext, redirect_stdout, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..cli import CheckoutParser  # noqa: TID252  Use the selected checkout.
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from . import _native as observation
from ._model import (
    GIB,
    MAX_RECEIPT_BYTES,
    RECEIPT_ALLOCATION_MARGIN,
    RECEIPT_FINAL_TIMEOUT,
    RECEIPT_SETUP_TIMEOUT,
    SCHEMA,
    Document,
)
from ._sampling import Sampler, operation_limit
from ._summary import check_window

host_observation = admission.observation
digest = admission.digest
file_identity = observation.file_identity
MINIMAL_PROFILE = isolated.MINIMAL_PROFILE


def preparation_account(  # noqa: PLR0913  Argo reserves extra bytes against this same disk account.
    directory: Path,
    parent: int,
    request: Document,
    host_id: str,
    cold: Document,
    *,
    additional_bytes: int = 0,
) -> Document:
    """Charge capped output and caller overhead to the same physical store."""
    candidates = [
        item
        for item in request["disk"]
        if item["category"] == "preparation"
        and item["limitBytes"] > 0
        and directory.is_relative_to(Path(item["path"]))
    ]
    if len(candidates) != 1:
        raise ValueError("Receipt directory requires one containing admitted preparation account")
    account = candidates[0]
    path = host_observation.ordinary_path(account["path"])
    mounts = host_observation.mount_records()
    host_observation.physical_filesystem(path, mounts=mounts)
    host_observation.physical_filesystem(directory, mounts=mounts)
    if any(mount != path and mount.is_relative_to(path) for mount, _ in mounts):
        raise ValueError("A preparation account cannot contain a nested mount")
    directory_id = file_identity(os.fstat(parent))
    account_id = file_identity(path.stat())
    filesystem_id = digest([host_id, account_id[0]])
    if directory_id[0] != account_id[0] or filesystem_id not in {
        item["filesystemId"] for item in cold["admission"]["filesystems"]
    }:
        raise failure.IdentityMismatch("Receipt directory differs from its admitted physical store")
    used = host_observation.allocated_disk_bytes([path])[path]
    available = os.fstatvfs(parent)
    if (
        file_identity(path.stat()) != account_id
        or file_identity(directory.stat(follow_symlinks=False)) != directory_id
    ):
        raise failure.IdentityMismatch("Preparation account or receipt directory changed")
    receipt_bound = MAX_RECEIPT_BYTES + RECEIPT_ALLOCATION_MARGIN + additional_bytes
    if (
        used + receipt_bound > account["limitBytes"]
        or available.f_bavail * available.f_frsize < 10 * GIB + receipt_bound
    ):
        raise failure.Failure({"category": "resource-bound-exceeded", "phase": "receipt-setup"})
    return {
        "account": account["id"],
        "filesystemId": filesystem_id,
        "maximumReceiptBytes": MAX_RECEIPT_BYTES,
    }


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = CheckoutParser(description=__doc__)
    parser.add_argument("action", choices=("collect",))
    parser.add_argument("--consumer", required=True)
    parser.add_argument("--docker-context", required=True)
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument("--https-port", type=int)
    parser.add_argument("--request", type=Path)
    parser.add_argument("--host-id")
    parser.add_argument("--duration-seconds", type=int, default=30)
    parser.add_argument("--interval-seconds", type=int, default=3)
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--confirm-target")
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args(argv)


@dataclass
class _Receipt:
    handle: BinaryIO
    base: Document
    collection_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    committed: int = 0

    def recover(self) -> bool:
        if self.handle.tell() == self.committed:
            return False
        self.handle.seek(self.committed)
        self.handle.truncate()
        return True

    def write(self, record: Document) -> None:
        payload = (
            json.dumps(
                {**self.base, "collectionId": self.collection_id, **record},
                separators=(",", ":"),
            ).encode("utf-8")
            + b"\n"
        )
        if self.committed + len(payload) > MAX_RECEIPT_BYTES:
            raise failure.Failure(
                {"category": "resource-bound-exceeded", "phase": "receipt-writing"}
            )
        self.recover()
        remaining = memoryview(payload)
        while remaining:
            written = self.handle.write(remaining)
            if written is None or written <= 0:
                raise OSError("Receipt write did not make progress")
            remaining = remaining[written:]
        os.fsync(self.handle.fileno())
        self.committed += len(payload)


def _setup(
    resources: ExitStack, sampler: Sampler, target: Target, args: argparse.Namespace, base: Document
) -> tuple[Document, Document, _Receipt]:
    receipt = Path(os.path.abspath(args.receipt))
    if (
        receipt.parent != target.directory
        or target.directory.resolve(strict=True) != target.directory
        or receipt.suffix != ".jsonl"
    ):
        raise ValueError("New JSONL receipt must be inside the target's private state directory")
    request = json.loads(isolated.read_bounded(args.request))
    _, cold, _ = sampler.bootstrap_identity(target, request, args.host_id)
    charge_baseline = observation.tooling_endpoint(request, cold["memoryAccountIdentities"])
    parent = os.open(target.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        disk_charge = preparation_account(target.directory, parent, request, args.host_id, cold)
        descriptor = os.open(
            receipt.name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=parent,
        )
        handle = resources.enter_context(os.fdopen(descriptor, "wb", buffering=0))
        os.fsync(parent)
    finally:
        os.close(parent)
    sink = _Receipt(handle, base)
    sink.write(
        {
            "record": "start",
            "createdAtUnixNs": time.time_ns(),
            "preparationDiskCharge": disk_charge,
        }
    )
    return request, charge_baseline, sink


def _target(args: argparse.Namespace) -> Target:
    with operation_limit(RECEIPT_SETUP_TIMEOUT) if args.execute else nullcontext():
        target = Target(
            args.consumer,
            args.docker_context,
            args.state_root,
            MINIMAL_PROFILE,
            args.https_port,
        )
    if not target.consumer.startswith("qual-"):
        raise ValueError("Disposable target required")
    check_window(args.duration_seconds, args.interval_seconds)
    return target


@dataclass
class Command:
    """Keep offline preview separate from confirmed private collection."""

    sampler: Sampler

    def main(self, argv: list[str] | None = None) -> int:
        """Run the original collect command and return its public status."""
        args = _arguments(argv)
        phase = "invocation"
        try:
            target = _target(args)
            base = {
                "schema": SCHEMA,
                "target": target.name,
                "profile": target.profile,
                "installedAcceptance": False,
            }
            if not args.execute:
                print(  # noqa: T201  Public JSON output.
                    json.dumps(
                        {
                            **base,
                            "execution": "not-performed",
                            "durationSeconds": args.duration_seconds,
                            "intervalSeconds": args.interval_seconds,
                        }
                    )
                )
                return 0
            if (
                args.confirm_target != target.name
                or not args.request
                or not args.host_id
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", args.host_id)
                or not args.receipt
            ):
                raise ValueError("Exact confirmation, admission request, host and receipt required")
            with ExitStack() as resources:
                phase = "receipt-setup"
                with operation_limit(RECEIPT_SETUP_TIMEOUT):
                    request, charge_baseline, sink = _setup(
                        resources, self.sampler, target, args, base
                    )
                # Existing bounded helpers print fixed progress banners only.
                with redirect_stdout(sys.stderr):
                    result = self.sampler.collect(
                        target,
                        request,
                        args.host_id,
                        duration=args.duration_seconds,
                        interval=args.interval_seconds,
                        write=sink.write,
                        charge_baseline=charge_baseline,
                    )
                phase = "receipt-finalization"
                try:
                    with operation_limit(RECEIPT_FINAL_TIMEOUT):
                        sink.write({"record": "result", **result})
                except (Exception, KeyboardInterrupt):
                    with (
                        suppress(Exception, KeyboardInterrupt),
                        operation_limit(RECEIPT_FINAL_TIMEOUT),
                    ):
                        if sink.recover():
                            os.fsync(sink.handle.fileno())
                    raise
            print(  # noqa: T201  Public JSON output.
                json.dumps(
                    {
                        **base,
                        "collectionId": sink.collection_id,
                        "state": result["state"],
                        "sampleCount": result["sampleCount"],
                        "runtimeAttributionState": result["runtimeAttribution"]["state"],
                        "reasons": result["reasons"],
                        **({"failure": result["failure"]} if "failure" in result else {}),
                    }
                )
            )
            return 0 if result["state"] == "observed" else 1
        except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001  Sanitize public failures.
            print(  # noqa: T201  Public JSON output.
                json.dumps(
                    {
                        "schema": SCHEMA,
                        "state": "incomplete",
                        "installedAcceptance": False,
                        "failure": failure.evidence(error, phase, "invalid-configuration"),
                    }
                )
            )
            return 1
