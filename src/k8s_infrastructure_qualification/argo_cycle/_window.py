"""Observe the native peak receipt as its single collector appends it."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO
from uuid import UUID

type Document = dict[str, Any]


@dataclass(frozen=True)
class WindowSpec:
    """Freeze the producer's limits and error types for one observed window."""

    duration: int
    interval: int
    second: int
    max_bytes: int
    mismatch: type[ValueError]
    failure: Callable[[Document], ValueError]


class Window:
    """Follow only complete records and retain bounded timing checkpoints."""

    def __init__(
        self,
        spec: WindowSpec,
        path: Path,
        resources: ExitStack,
        common: Document,
        provenance: Document,
    ) -> None:
        self.spec = spec
        self.path = path
        self.resources = resources
        self.common = common
        self.provenance = provenance
        self.duration = spec.duration
        self.interval = spec.interval
        self.handle: BinaryIO | None = None
        self.collection: str | None = None
        self.created: int | None = None
        self.start: int | None = None
        self.end: float | None = None
        self.samples: list[tuple[int, int]] = []
        self.result: Document | None = None
        self.checksum = hashlib.sha256()
        self.final_info: tuple[int, int, int] | None = None

    def refresh(self) -> None:
        """Read available records from the exact private collector file."""
        if self.handle is None:
            try:
                descriptor = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                return
            self.handle = self.resources.enter_context(os.fdopen(descriptor, "rb"))
        info = self.receipt_info()
        while self.handle.tell() < info.st_size:
            offset = self.handle.tell()
            line = self.handle.readline(info.st_size - offset)
            if not line.endswith(b"\n"):
                self.handle.seek(offset)
                break
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("Invalid collector record")
            self.append(row)
            self.checksum.update(line)

    def receipt_info(self) -> os.stat_result:
        """Recheck that the path identifies the original private descriptor."""
        if self.handle is None:
            raise ValueError("Missing collector window or receipt")
        info = os.fstat(self.handle.fileno())
        try:
            named = self.path.lstat()
        except FileNotFoundError:
            raise self.spec.mismatch("Private collector receipt disappeared") from None
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
            or not os.path.samestat(info, named)
            or not self.handle.tell() <= info.st_size <= self.spec.max_bytes
        ):
            raise self.spec.mismatch("Private collector receipt changed")
        return info

    def final_digest(self) -> str:
        """Prove the finalized bytes match the records already observed."""
        if self.handle is None:
            raise ValueError("Missing collector window or receipt")
        info = self.receipt_info()
        if self.handle.tell() != info.st_size:
            raise ValueError("Collector receipt ends with a partial record")
        self.final_info = (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        checksum = hashlib.sha256()
        offset = 0
        while offset < info.st_size:
            chunk = os.pread(self.handle.fileno(), min(65536, info.st_size - offset), offset)
            if not chunk:
                raise self.spec.mismatch("Collector receipt shrank after completion")
            checksum.update(chunk)
            offset += len(chunk)
        self.verify_final()
        if checksum.digest() != self.checksum.digest():
            raise self.spec.mismatch("Collector receipt changed during observation")
        return f"sha256:{checksum.hexdigest()}"

    def verify_final(self) -> None:
        """Require the same finalized receipt before passing its path to Argo."""
        info = self.receipt_info()
        if self.final_info != (info.st_size, info.st_mtime_ns, info.st_ctime_ns):
            raise self.spec.mismatch("Collector receipt changed after completion")

    def append(self, row: Document) -> None:
        """Validate the collector's ordering, identity and requested cadence."""
        record = row.get("record")
        collection = row.get("collectionId")
        if (
            not isinstance(collection, str)
            or str(UUID(collection)) != collection
            or any(row.get(key) != value for key, value in self.common.items())
            or self.collection is not None
            and collection != self.collection
            or self.result is not None
        ):
            raise self.spec.mismatch("Unexpected collector receipt identity or sequence")
        if self.collection is None:
            if record != "start" or type(row.get("createdAtUnixNs")) is not int:
                raise ValueError("Expected the native collector start")
            self.collection = collection
            self.created = row["createdAtUnixNs"]
        elif record == "result":
            self.result = row
        elif self.start is None:
            start = row.get("windowStartUnixNs")
            now = time.time_ns()
            if (
                record != "window"
                or any(row.get(key) != value for key, value in self.provenance.items())
                or row.get("requestedDurationSeconds") != self.duration
                or row.get("intervalSeconds") != self.interval
                or type(start) is not int
                or not self.created
                or not self.created <= start <= now
            ):
                raise self.spec.mismatch("Collector window differs from the original attempt")
            self.start = start
            self.end = time.monotonic() + self.duration - (now - start) / self.spec.second
        else:
            self._sample(row)

    def _sample(self, row: Document) -> None:
        record = row.get("record")
        begin, end = row.get("startedElapsedNs"), row.get("finishedElapsedNs")
        index = len(self.samples)
        step = self.interval * self.spec.second
        if (
            record != "sample"
            or type(row.get("index")) is not int
            or row["index"] != index
            or index > self.duration // self.interval
            or type(begin) is not int
            or type(end) is not int
            or not index * step <= begin <= (index + 1) * step
            or not begin <= end <= begin + step
            or self.samples
            and (begin < self.samples[-1][1] or not 0 < begin - self.samples[-1][0] <= 2 * step)
        ):
            raise ValueError("Collector sample exceeds the requested cadence")
        self.samples.append((begin, end))

    def require_remaining(self, seconds: int) -> None:
        """Refuse the next mutation when the live window has lost its margin."""
        if self.end is None or self.end - time.monotonic() < seconds:
            raise self.spec.failure({"category": "inadequate-window", "phase": "window-budget"})

    def opening(self) -> int:
        """Return the durable opening sample's actual completion time."""
        if self.start is None or self.handle is None:
            raise ValueError("Missing collector window or receipt")
        os.fsync(self.handle.fileno())
        return self.start + self.samples[0][1]

    def closing(self, resume_completed: int) -> list[int]:
        """Find samples that started strictly after observed restoration."""
        if self.start is None:
            raise ValueError("Missing collector window or receipt")
        return [
            self.start + begin
            for begin, _end in self.samples
            if self.start + begin > resume_completed
        ]

    def completed(self, code: int, report: Document) -> None:
        """Require finished native cadence and leave scoped coverage to Argo."""
        result = self.result or {}
        state = result.get("state")
        if (
            self.start is None
            or len(self.samples) != 1 + self.duration // self.interval
            or result.get("sampleCount") != len(self.samples)
            or result.get("windowEndElapsedNs") != self.samples[-1][1]
            or "failure" in result
            or "failure" in report
            or report.get("collectionId") != self.collection
            or report.get("sampleCount") != len(self.samples)
            or report.get("state") != state
            or (code, state) not in {(0, "observed"), (1, "incomplete")}
        ):
            diagnostic = result.get("failure", report.get("failure"))
            category = diagnostic.get("category") if isinstance(diagnostic, dict) else None
            if category not in {"timeout", "cancelled", "identity-mismatch"}:
                category = "incomplete-collection"
            raise self.spec.failure({"category": category, "phase": "collector-completion"})
