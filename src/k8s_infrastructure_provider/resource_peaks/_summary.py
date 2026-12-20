"""Calculate peak and interval evidence without accessing a target."""

from dataclasses import dataclass, field
from itertools import pairwise

from ._model import (
    CPU_FIELDS,
    GIB,
    MAX_DURATION_SECONDS,
    MAX_INTERVAL_SECONDS,
    MAX_SAMPLES,
    SECOND,
    Document,
)


def summarize_cgroup(samples: list[Document | None], *, max_gap_ns: int) -> Document:
    """Preserve observed memory when coverage is incomplete; withhold invalid CPU deltas."""
    observed = [sample for sample in samples if sample is not None]
    if not observed:
        return {
            "state": "missing",
            "reasons": ["missing-sample"],
            "sampledMemoryMaxBytes": None,
            "lifetimeMemoryPeakBytes": None,
            "intervalCpuDelta": None,
            "cpuIntervalElapsedNs": None,
        }
    reasons = []
    identities = {sample["cgroupIdentity"] for sample in observed}
    if len(identities) != 1:
        reasons.append("cgroup-lifetime-changed")
    if len(observed) != len(samples):
        reasons.append("missing-sample")
    if len(observed) < 2:
        reasons.append("missing-endpoint")
    if any(
        not 0 < after["elapsedNs"] - before["elapsedNs"] <= max_gap_ns
        for before, after in pairwise(observed)
    ):
        reasons.append("stale-or-unordered-sample")
    peak_reset = any(
        after["lifetimeMemoryPeakBytes"] < before["lifetimeMemoryPeakBytes"]
        for before, after in pairwise(observed)
    )
    if peak_reset or any(
        any(after["cpu"][key] < before["cpu"][key] for key in CPU_FIELDS.values())
        for before, after in pairwise(observed)
    ):
        reasons.append("kernel-counter-regressed")
    first, last = observed[0], observed[-1]
    return {
        "state": "incomplete" if reasons else "observed",
        "reasons": reasons,
        "cgroupIdentity": next(iter(identities)) if len(identities) == 1 else None,
        "sampledMemoryMaxBytes": max(sample["memoryCurrentBytes"] for sample in observed),
        "lifetimeMemoryPeakBytes": last["lifetimeMemoryPeakBytes"]
        if len(identities) == 1 and not peak_reset
        else None,
        "intervalCpuDelta": (
            {key: last["cpu"][key] - first["cpu"][key] for key in CPU_FIELDS.values()}
            if not reasons
            else None
        ),
        "cpuIntervalElapsedNs": [first["elapsedNs"], last["elapsedNs"]] if not reasons else None,
    }


def init_overlap(containers: list[Document], nodes: Document) -> list[Document]:
    """Report same-frame, same-node co-observation without summing independent peaks."""
    active: dict[str, list[Document]] = {}
    for container in containers:
        if (
            container["state"] == "running"
            and container["counters"] is not None
            and container["counters"]["populated"]
        ):
            active.setdefault(container["node"], []).append(container)
    result = []
    for node, rows in active.items():
        metric = nodes[node] or {}
        for row in rows:
            if row["kind"] == "init":
                result.append(
                    {
                        "node": node,
                        "initContainerId": row["containerId"],
                        "restartableInit": row["restartableInit"],
                        "coObservedContainerIds": [
                            other["containerId"] for other in rows if other is not row
                        ],
                        "nodeCountersElapsedNs": metric.get("elapsedNs"),
                        "nodeMemoryCurrentBytes": metric.get("memoryCurrentBytes"),
                    }
                )
    return result


def summarize_attempts(
    samples: list[Document], window_start_ns: int, max_gap: int, missing: set[str]
) -> tuple[Document, int]:
    history = _History()
    for index, frame in enumerate(samples):
        for row in frame["containers"]:
            history.record(row, index, missing)
    containers = {
        ref: _summarize_attempt(rows, samples, window_start_ns, max_gap, missing)
        for ref, rows in history.attempts.items()
    }
    waiting, attempted = history.waiting, history.attempted
    pending = {key: index for key, index in waiting.items() if key not in attempted}
    if any(index != len(samples) - 1 for index in pending.values()):
        missing.add("pending-container-status-lost")
    return containers, sum(index == len(samples) - 1 for index in pending.values())


type Logical = tuple[str, str, str]


@dataclass
class _History:
    attempts: dict[str, dict[int, Document]] = field(default_factory=dict)
    waiting: dict[Logical, int] = field(default_factory=dict)
    attempted: set[Logical] = field(default_factory=set)
    restarts: dict[Logical, int] = field(default_factory=dict)

    def record(self, row: Document, index: int, missing: set[str]) -> None:
        logical = (row["podUid"], row["kind"], row["containerName"])
        restart_count = row["restartCount"]
        if restart_count is not None:
            if logical in self.restarts and restart_count not in {
                self.restarts[logical],
                self.restarts[logical] + 1,
            }:
                missing.add("container-restart-history-gap")
            self.restarts[logical] = restart_count
        if row["state"] == "terminated" and (
            row["startedAtNs"] is None or row["finishedAtNs"] is None
        ):
            missing.add("container-attempt-chronology-unavailable")
        reference = row["containerId"]
        if reference is not None:
            self.attempts.setdefault(reference, {})[index] = row
            self.attempted.add(logical)
        elif row["state"] == "waiting" and restart_count == 0:
            self.waiting[logical] = index
        else:
            missing.add("container-attempt-unavailable")


def _summarize_attempt(
    rows: dict[int, Document],
    samples: list[Document],
    window_start_ns: int,
    max_gap: int,
    missing: set[str],
) -> Document:
    first = next(iter(rows.values()))
    metadata = {
        key: first[key]
        for key in (
            "node",
            "podUid",
            "podName",
            "namespace",
            "containerName",
            "kind",
            "restartableInit",
        )
    }
    starts = {row["startedAtNs"] for row in rows.values() if row["startedAtNs"] is not None}
    finishes = {row["finishedAtNs"] for row in rows.values() if row["finishedAtNs"] is not None}
    started = next(iter(starts)) if len(starts) == 1 else None
    finished = next(iter(finishes)) if len(finishes) == 1 else None
    if (
        len(starts) > 1
        or len(finishes) > 1
        or any(any(row[key] != value for key, value in metadata.items()) for row in rows.values())
    ):
        missing.add("container-attempt-identity-changed")
    counters, coverage_reasons = _coverage(samples, rows, window_start_ns, started, finished)
    summary = summarize_cgroup(counters, max_gap_ns=max_gap)
    if coverage_reasons:
        summary.update(
            state="incomplete",
            reasons=[*summary["reasons"], *sorted(coverage_reasons)],
            lastObservedLifetimeMemoryPeakBytes=summary["lifetimeMemoryPeakBytes"],
            observedCpuDelta=summary["intervalCpuDelta"],
            observedCpuIntervalElapsedNs=summary["cpuIntervalElapsedNs"],
            lifetimeMemoryPeakBytes=None,
            intervalCpuDelta=None,
            cpuIntervalElapsedNs=None,
        )
    return {
        **metadata,
        "startedAtNs": started,
        "finishedAtNs": finished,
        **summary,
    }


def _termination(row: Document) -> set[str]:
    reasons = set()
    if row["startedAtNs"] is None or row["finishedAtNs"] is None:
        reasons.add("container-attempt-chronology-unavailable")
    if row["counters"] is None or row["counters"].get("populated") is not False:
        reasons.add("termination-native-coverage-missing")
    return reasons


def _coverage(
    samples: list[Document],
    rows: dict[int, Document],
    window_start_ns: int,
    started: int | None,
    finished: int | None,
) -> tuple[list[Document | None], set[str]]:
    counters: list[Document | None] = []
    coverage_reasons = set()
    for index, frame in enumerate(samples):
        row = rows.get(index)
        if row is None:
            if (
                started is not None
                and started < window_start_ns + frame["finishedElapsedNs"]
                and (
                    finished is None
                    or finished + SECOND > window_start_ns + frame["startedElapsedNs"]
                )
            ):
                counters.append(None)
            continue
        if row["state"] == "running" or row["counters"] is not None:
            counters.append(row["counters"])
        if row["state"] == "terminated":
            coverage_reasons.update(_termination(row))
            break
    return counters, coverage_reasons


def summarize(
    samples: list[Document], interval_seconds: int, *, window_start_ns: int = 0
) -> Document:
    max_gap = 2 * interval_seconds * SECOND
    groups = {
        kind: {
            name: summarize_cgroup(
                [sample[kind].get(name) for sample in samples], max_gap_ns=max_gap
            )
            for name in sorted(set().union(*(sample[kind].keys() for sample in samples)))
        }
        for kind in ("nodes", "tooling")
    }
    missing: set[str] = set()
    if any(
        frame["finishedElapsedNs"] - frame["startedElapsedNs"] > interval_seconds * SECOND
        for frame in samples
    ):
        missing.add("sample-scan-exceeded-interval")
    containers, pending = summarize_attempts(samples, window_start_ns, max_gap, missing)
    groups["containers"] = containers
    for kind, metrics in groups.items():
        if any(value["state"] != "observed" for value in metrics.values()):
            missing.add(f"{kind}-coverage-incomplete")
    if not containers:
        missing.add("no-container-attempts-observed")
    if (
        any(
            not 0 < after["startedElapsedNs"] - before["startedElapsedNs"] <= max_gap
            for before, after in pairwise(samples)
        )
        or len(samples) < 2
    ):
        missing.add("stale-or-insufficient-samples")
    host_min = min((frame["host"]["memAvailableBytes"] for frame in samples), default=None)
    filesystems = {}
    for key in sorted(set().union(*(frame["filesystems"].keys() for frame in samples))):
        values = [frame["filesystems"][key] for frame in samples]
        filesystems[key] = {
            "sampledUsedMaxBytes": max(value["usedBytes"] for value in values),
            "sampledAvailableMinBytes": min(value["availableBytes"] for value in values),
        }
    return {
        "state": "incomplete" if missing else "observed",
        "reasons": sorted(missing),
        "runtimeAttribution": _attribution(samples),
        "sampleCount": len(samples),
        "pendingContainerCount": pending,
        **groups,
        "hostSampledMemAvailableMinBytes": host_min,
        "filesystems": filesystems,
        "sampledPressure": {
            "memoryFloorBreached": host_min < 4 * GIB if host_min is not None else None,
            "diskFloorBreachedFilesystemIds": [
                key
                for key, value in filesystems.items()
                if value["sampledAvailableMinBytes"] < 10 * GIB
            ]
            if filesystems
            else None,
        },
        "initOverlap": _overlap(samples, containers),
    }


def _attribution(samples: list[Document]) -> Document:
    unattributed_ids = set()
    unattributed_with_counters = 0
    unattributed_without_counters = 0
    for frame in samples:
        for scope in frame.get("unattributedRuntimeScopes", []):
            unattributed_ids.add((scope["node"], scope["scopeId"]))
            unattributed_with_counters += scope["counters"] is not None
            unattributed_without_counters += scope["counters"] is None

    return {
        "state": "incomplete" if unattributed_ids else "observed" if samples else "missing",
        "reasons": ["runtime-scope-attribution-unavailable"]
        if unattributed_ids
        else ["no-scope-inventory-samples"]
        if not samples
        else [],
        "unattributedScopeCount": len(unattributed_ids),
        "unattributedScopeObservationsWithCounters": unattributed_with_counters,
        "unattributedScopeObservationsWithoutCounters": unattributed_without_counters,
    }


def _overlap(samples: list[Document], containers: Document) -> Document:
    overlap = [entry for frame in samples for entry in frame["initOverlap"]]
    concurrent = [
        item["nodeMemoryCurrentBytes"]
        for item in overlap
        if item["coObservedContainerIds"] and item["nodeMemoryCurrentBytes"] is not None
    ]
    missing_init = any(
        item["kind"] == "init" and item["state"] != "observed" for item in containers.values()
    ) or any(
        item["kind"] == "init" and item["state"] != "waiting" and item["containerId"] is None
        for frame in samples
        for item in frame["containers"]
    )
    return {
        "state": "incomplete" if missing_init else "co-observed" if concurrent else "not-observed",
        "initObservations": len(overlap),
        "sampledConcurrentNodeMemoryMaxBytes": max(concurrent, default=None),
    }


def check_window(duration: int, interval: int) -> None:
    if not (
        10 <= duration <= MAX_DURATION_SECONDS
        and 2 <= interval <= MAX_INTERVAL_SECONDS
        and duration % interval == 0
        and 1 + duration // interval <= MAX_SAMPLES
    ):
        raise ValueError("A divisible bounded interval and at most 61 samples are required")
