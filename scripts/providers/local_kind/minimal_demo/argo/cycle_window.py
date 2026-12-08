"""Observe the native peak receipt as its single collector appends it."""

from __future__ import annotations

import json
import os
import stat
import time
from contextlib import ExitStack
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from .....runtime import diagnostics as failure
from .. import resource_peaks

SECOND = resource_peaks.SECOND


class Window:
    """Follow only complete records and retain bounded timing checkpoints."""

    def __init__(
        self,
        path: Path,
        resources: ExitStack,
        common: dict,
        provenance: dict,
        duration: int,
        interval: int,
    ) -> None:
        self.path = path
        self.resources = resources
        self.common = common
        self.provenance = provenance
        self.duration = duration
        self.interval = interval
        self.handle: BinaryIO | None = None
        self.collection: str | None = None
        self.created: int | None = None
        self.start: int | None = None
        self.end: float | None = None
        self.samples: list[tuple[int, int]] = []
        self.result: dict | None = None

    def refresh(self) -> None:
        """Read available records from the exact private collector file."""
        if self.handle is None:
            try:
                descriptor = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                return
            self.handle = self.resources.enter_context(os.fdopen(descriptor, "rb"))
        info = os.fstat(self.handle.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
            or not os.path.samestat(info, self.path.lstat())
            or not self.handle.tell() <= info.st_size <= resource_peaks.MAX_RECEIPT_BYTES
        ):
            raise failure.IdentityMismatch("Private collector receipt changed")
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

    def append(self, row: dict) -> None:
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
            raise failure.IdentityMismatch("Unexpected collector receipt identity or sequence")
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
                raise failure.IdentityMismatch("Collector window differs from the original attempt")
            self.start = start
            self.end = time.monotonic() + self.duration - (now - start) / SECOND
        else:
            begin, end = row.get("startedElapsedNs"), row.get("finishedElapsedNs")
            index = len(self.samples)
            step = self.interval * SECOND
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
            raise failure.Failure({"category": "inadequate-window", "phase": "window-budget"})

    def opening(self) -> int:
        """Return the durable opening sample's actual completion time."""
        assert self.start is not None and self.handle is not None
        os.fsync(self.handle.fileno())
        return self.start + self.samples[0][1]

    def closing(self, resume_completed: int) -> list[int]:
        """Find samples that started strictly after observed restoration."""
        assert self.start is not None
        return [
            self.start + begin
            for begin, _end in self.samples
            if self.start + begin > resume_completed
        ]

    def completed(self, code: int, report: dict) -> None:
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
            raise failure.Failure({"category": category, "phase": "collector-completion"})
