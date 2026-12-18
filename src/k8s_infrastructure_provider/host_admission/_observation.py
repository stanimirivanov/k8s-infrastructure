"""Bounded, read-only Linux physical-host observation; no Docker/VM assumptions."""

from __future__ import annotations

import os
import platform
import signal
import time
from pathlib import Path
from typing import Any, TypedDict

from ..runtime import checked_output  # noqa: TID252  Use the selected provider's bounded runner.
from . import _policy as model
from ._request import Request


class _DiskMetric(TypedDict):
    physicalId: str
    filesystemId: str
    availableBytes: int
    residentBytes: int


class Observation(TypedDict):
    """Bind measured counters to a single boot, request and point in time."""

    version: int
    requestDigest: str
    hostId: str
    target: str
    observedAt: int
    memAvailableBytes: int
    memory: dict[str, dict[str, int | str]]
    disk: dict[str, _DiskMetric]


def host_id() -> str:
    """Boot identity changes on restart, invalidating all earlier host samples."""
    if platform.system() != "Linux":
        raise model.Refusal("Only native Linux hosts supported", code="unsupported-host")
    return model.digest(Path("/proc/sys/kernel/random/boot_id").read_text().strip())


CGROUP_ROOT = Path("/sys/fs/cgroup")


def collector_cgroup() -> Path:
    """Locate the collector in the unified cgroup hierarchy."""
    for line in Path("/proc/self/cgroup").read_text().splitlines():
        if line.startswith("0::/"):
            return CGROUP_ROOT / line[4:]
    raise model.Refusal("Unified cgroup v2 required", code="missing-prerequisite")


def mem_available() -> int:
    """Read the Linux host memory headroom in bytes."""
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return model.integer(int(line.split()[1])) * 1024
    raise model.Refusal("MemAvailable unavailable", code="host-evidence-unavailable")


def mount_records() -> list[tuple[Path, str]]:
    """Decode the mount table including escaped path characters."""
    records = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        before, after = line.split(" - ", 1)
        raw = before.split()[4]
        for encoded, decoded in ((r"\040", " "), (r"\011", "\t"), (r"\012", "\n"), (r"\134", "\\")):
            raw = raw.replace(encoded, decoded)
        records.append((Path(raw), after.split()[0]))
    return records


def mount_points() -> list[Path]:
    """Return mounted paths for existing observation clients."""
    return [path for path, _ in mount_records()]


def physical_filesystem(path: Path, *, mounts: list[tuple[Path, str]] | None = None) -> None:
    """Require the most specific backing mount to be local ext4."""
    records = mount_records() if mounts is None else mounts
    candidates = [(mount, kind) for mount, kind in records if path.is_relative_to(mount)]
    if not candidates or max(candidates, key=lambda item: len(item[0].parts))[1] not in {
        "ext4",
    }:
        raise model.Refusal(
            "Only native local ext4 physical stores are supported", code="unsupported-storage"
        )


def ordinary_path(value: str) -> Path:
    """Reject relative, redirected and missing account paths."""
    path = Path(value)
    if not path.is_absolute() or path.resolve(strict=True) != path or not path.is_dir():
        raise model.Refusal("Ordinary absolute directory required", code="invalid-request")
    return path


def memory_observation(request: Request | dict[str, Any]) -> dict[str, dict[str, int | str]]:
    """Measure anonymous memory only inside distinct capped scopes."""
    result: dict[str, dict[str, int | str]] = {}
    paths: list[Path] = []
    collector = collector_cgroup().resolve(strict=True)
    collector_accounted = False
    for item in request["memory"]:
        if "cgroup" not in item:
            if item["kind"] == "tooling":
                raise model.Refusal("Tooling requires an enforced cgroup", code="invalid-request")
            result[item["id"]] = {"residentBytes": 0}
            continue
        path = ordinary_path(item["cgroup"])
        if not path.is_relative_to(CGROUP_ROOT) or any(
            path == previous or path.is_relative_to(previous) or previous.is_relative_to(path)
            for previous in paths
        ):
            raise model.Refusal(
                "Overlapping or unsupported cgroup accounts", code="invalid-request"
            )
        paths.append(path)
        result[item["id"]] = _memory_metric(path, item["limitBytes"])
        if item["kind"] == "tooling":
            _check_cpu(path, item["cpuMillicores"])
            collector_accounted |= collector == path or collector.is_relative_to(path)
    if not collector_accounted:
        raise model.Refusal(
            "Collector is not inside the declared bounded tooling cgroup", code="invalid-request"
        )
    return result


def _check_cpu(path: Path, limit: int) -> None:
    quota, period = map(int, (path / "cpu.max").read_text().split())
    if period <= 0 or quota <= 0 or quota * 1000 > limit * period:
        raise model.Refusal("Tooling CPU exceeds requested bound", code="invalid-request")


def _memory_metric(path: Path, limit: int) -> dict[str, int | str]:
    bound = model.integer(int((path / "memory.max").read_text()))
    current = model.integer(int((path / "memory.current").read_text()))
    if bound > limit or current > limit:
        raise model.Refusal("Cgroup memory exceeds requested bound", code="invalid-request")
    stats = dict(line.split() for line in (path / "memory.stat").read_text().splitlines())
    # File cache can also be included in MemAvailable. Credit only anon,
    # conservatively excluding reclaimable cache and all unknown metrics.
    if "anon" not in stats:
        raise model.Refusal("Missing anonymous memory metric", code="invalid-observation")
    resident = model.integer(int(stats["anon"]))
    if resident > current:
        raise model.Refusal("Inconsistent cgroup observation; retry", code="invalid-observation")
    info = path.stat()
    return {
        "residentBytes": resident,
        "cgroupId": model.digest([info.st_dev, info.st_ino]),
    }


def allocated_disk_bytes(paths: list[Path]) -> dict[Path, int]:
    """Measure native allocated bytes with the existing five-second disk-scan limit."""
    # One GNU du invocation deduplicates hardlinks across roots. Separate scans
    # would credit the same allocated blocks twice and could over-admit growth.
    measured = checked_output(
        [
            "du",
            "--summarize",
            "--block-size=1",
            "--one-file-system",
            "--null",
            "--",
            *(str(path) for path in paths),
        ],
        Path("/"),
        env=dict(os.environ),
        timeout=5,
        limit=64 * (4096 + 32),
    )
    resident_by_path = {}
    for record in os.fsdecode(measured).split("\0"):
        if record:
            size, name = record.split("\t", 1)
            resident_by_path[Path(name)] = model.integer(int(size))
    if set(resident_by_path) != set(paths):
        raise model.Refusal(
            "Incomplete or overlapping physical disk observations", code="invalid-observation"
        )
    return resident_by_path


def collect(request: object, expected_host_id: str) -> Observation:
    """Bind the sample to the selected boot before and after the scan."""
    selected = model.validated(request)
    start = int(time.time())
    if host_id() != expected_host_id:
        raise model.Refusal("Host identity changed", code="identity-mismatch")
    memory = memory_observation(selected)
    disks = _disk_observation(selected, expected_host_id)
    if host_id() != expected_host_id:
        raise model.Refusal("Host identity changed during observation", code="identity-mismatch")
    return {
        "version": 1,
        "requestDigest": model.digest(request),
        "hostId": expected_host_id,
        "target": selected["target"],
        "observedAt": start,
        "memAvailableBytes": mem_available(),
        "memory": memory,
        "disk": disks,
    }


def _disk_observation(request: Request, expected_host_id: str) -> dict[str, _DiskMetric]:
    mounts = mount_records()
    paths: list[Path] = []
    disks: dict[str, _DiskMetric] = {}
    roots: dict[tuple[int, int], Path] = {}
    accounts = {}
    stores = {}
    for item in request["disk"]:
        path = ordinary_path(item["path"])
        physical_filesystem(path, mounts=mounts)
        if any(
            path != previous and (path.is_relative_to(previous) or previous.is_relative_to(path))
            for previous in paths
        ):
            raise model.Refusal("Overlapping disk accounts", code="invalid-request")
        paths.append(path)
        if any(mount != path and mount.is_relative_to(path) for mount, _ in mounts):
            raise model.Refusal(
                "Nested mount requires a separate physical account", code="invalid-request"
            )
        before = path.stat()
        key = (before.st_dev, before.st_ino)
        roots.setdefault(key, path)
        accounts[item["id"]] = (path, key)
    resident_by_path = allocated_disk_bytes(list(roots.values()))
    for name, (path, key) in accounts.items():
        after = path.stat()
        if (after.st_dev, after.st_ino) != key:
            raise model.Refusal(
                "Physical account changed during observation", code="identity-mismatch"
            )
        if key[0] not in stores:
            statistics = os.statvfs(path)
            stores[key[0]] = statistics.f_bavail * statistics.f_frsize
        disks[name] = {
            "physicalId": model.digest([expected_host_id, *key]),
            "filesystemId": model.digest([expected_host_id, key[0]]),
            "availableBytes": stores[key[0]],
            "residentBytes": resident_by_path[roots[key]],
        }
    return disks


def observe(request: object, *, expected_host_id: str) -> Observation:
    """Maximum 30s total, 5s for the disk scan; no cleanup or provider access."""

    def expired(signum: int, frame: object) -> None:
        raise TimeoutError("Host observation exceeded 30s")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(30)
    try:
        return collect(request, expected_host_id)
    except model.Refusal:
        raise
    except ValueError:
        # Linux numeric metrics and GNU du records may be unavailable/malformed.
        raise model.Refusal("Malformed host metric", code="invalid-observation") from None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
