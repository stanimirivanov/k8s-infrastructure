"""One explicitly bounded observation window on the original capped target."""

from __future__ import annotations

import json
import signal
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..cold_start import Bootstrap  # noqa: TID252  Use the selected archive.
from ..cold_start import compat as cold  # noqa: TID252  Use the selected archive.
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from . import _native as observation
from ._model import IDENTITY_TIMEOUT, RECEIPT_SETUP_TIMEOUT, SAMPLING_GRACE, SECOND, Document
from ._summary import check_window, init_overlap, summarize, summarize_cgroup

host_observation = admission.observation
bootstrap = cold.checks
bounded_docker = cold.docker
digest = admission.digest
cgroup_sample = observation.cgroup_sample


@dataclass
class Measurement:
    owner: Document
    kubeconfig: str = field(repr=False)
    node_paths: dict[str, Path]
    nodes: Document
    store_paths: dict[str, Path]
    stores: Document
    tooling_ids: Document
    initial_tooling: Document
    provenance: Document


class OperationDeadline(BaseException):
    """Interrupt local reads even through fallback handlers for missing counters."""


@contextmanager
def operation_limit(seconds: int) -> Iterator[None]:
    """Give local reads a wall-clock limit and preserve partial receipts on SIGTERM."""

    def timed_out(_signum: int, _frame: object) -> None:
        raise OperationDeadline

    def stopped(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    old_alarm = signal.signal(signal.SIGALRM, timed_out)
    old_term = signal.signal(signal.SIGTERM, stopped)
    signal.alarm(seconds)
    try:
        with isolated.deadline(seconds):
            yield
    except OperationDeadline:
        raise TimeoutError("Peak collector deadline exhausted") from None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_alarm)
        signal.signal(signal.SIGTERM, old_term)


@dataclass
class _Window:
    duration: int
    interval: int
    write: Callable[[Document], None]
    samples: list[Document] = field(default_factory=list)
    start: int = 0


@dataclass
class Sampler:
    """Bind the selected provider to a bounded, foreground sample lifecycle."""

    provider: Bootstrap

    def owned_state(self, target: Target) -> Document:
        try:
            return self.provider.lifecycle.state.load(target)
        except ValueError:
            raise failure.IdentityMismatch("Exact consumer ownership is required") from None

    def bootstrap_identity(
        self, target: Target, request: Document, host_id: str
    ) -> tuple[Document, Document, str]:
        """Check exact admission and source using private local state only."""
        if not target.consumer.startswith("qual-") or target.profile != isolated.MINIMAL_PROFILE:
            raise ValueError("Disposable target required")
        artifact = self.provider.source_digest()
        bootstrap.validate_request(target, request, artifact)
        expected_host = host_observation.host_id()
        if expected_host != host_id:
            raise failure.IdentityMismatch("Host boot identity changed")
        owner = self.owned_state(target)
        cold = json.loads(isolated.read_bounded(bootstrap.artifact_path(target, "bootstrap.json")))
        admission = cold.get("admission", {})
        image = self.provider.lifecycle.profiles.load_profile(name=target.profile)["nodeImage"]
        if (
            owner["phase"] != "provisioned"
            or any(
                cold.get(key) != value
                for key, value in self.provider.lifecycle.profiles.identity(target).items()
            )
            or cold.get("coldBootstrapQualified") is not True
            or cold.get("stage") != "pre-cilium"
            or cold.get("phase") != "pre-cilium-allocatable"
            or cold.get("nonce") != owner["nonce"]
            or cold.get("artifactDigest") != artifact
            or cold.get("nodeImage") != image
            or admission.get("requestDigest") != digest(request)
            or admission.get("hostId") != host_id
            or admission.get("admitted") is not True
        ):
            raise failure.IdentityMismatch(
                "Exact successful cold bootstrap and admitted request required"
            )
        return owner, cold, artifact

    def bind(self, target: Target, request: Document, host_id: str) -> Measurement:
        """Refuse mismatched bootstrap admission before accessing the owned target."""
        owner, cold, artifact = self.bootstrap_identity(target, request, host_id)
        runtime = self.provider.lifecycle.runtime
        admission = cold["admission"]
        tooling_ids = cold["memoryAccountIdentities"]
        tooling = observation.tooling_endpoint(request, tooling_ids)
        endpoint = runtime.prerequisites(target)
        if endpoint != owner["endpoint"] or target.name not in runtime.clusters(target):
            raise failure.IdentityMismatch("Owned Docker endpoint or target changed")
        runtime_nodes = runtime.node_identity(target)
        if {name: node["id"] for name, node in runtime_nodes.items()} != owner["nodeIds"]:
            raise failure.IdentityMismatch("Owned node containers changed")
        try:
            kubeconfig = runtime.verify_context(target)
        except failure.CommandFailure:
            raise
        except ValueError:
            raise failure.IdentityMismatch("Exact consumer context is required") from None
        observation.verify_incarnation(target, kubeconfig, owner["incarnation"])
        self.provider.commands.remaining_timeout()
        nodes, node_paths = self._nodes(target, owner, cold)
        store_paths = self.physical_paths(target, owner["endpoint"], request)
        stores = observation.physical_ids(store_paths, host_id)
        if {item["filesystemId"] for item in stores.values()} != {
            item["filesystemId"] for item in admission["filesystems"]
        }:
            raise failure.IdentityMismatch("Physical filesystems differ from cold bootstrap")
        return Measurement(
            owner,
            kubeconfig,
            node_paths,
            nodes,
            store_paths,
            stores,
            tooling_ids,
            tooling,
            {
                "artifactDigest": artifact,
                "provider": self.provider.lifecycle.source_identity(target),
                "requestDigest": admission["requestDigest"],
                "bootstrapReceiptDigest": digest(cold),
                "hostId": host_id,
                "ownerNonce": owner["nonce"],
                "incarnation": owner["incarnation"],
                "nodeImage": cold["nodeImage"],
                "nodes": nodes,
                "stores": stores,
            },
        )

    def sample(  # noqa: PLR0913  Preserve positional timing inputs for pinned callers.
        self,
        target: Target,
        request: Document,
        bound: Measurement,
        elapsed: Callable[[], int],
        window_start_ns: int,
        interval_seconds: int,
    ) -> Document:
        started = elapsed()
        check_timeout = min(5, interval_seconds)
        if (
            host_observation.host_id() != bound.provenance["hostId"]
            or self.owned_state(target) != bound.owner
        ):
            raise failure.IdentityMismatch("Host or consumer ownership changed")
        observation.verify_incarnation(
            target, bound.kubeconfig, bound.owner["incarnation"], check_timeout
        )
        self.provider.commands.remaining_timeout()
        rows = observation.inventory(
            target, bound.kubeconfig, set(bound.nodes), window_start_ns, timeout=check_timeout
        )
        if any(
            timestamp is not None and timestamp > time.time_ns() + SECOND
            for row in rows
            for timestamp in (row["startedAtNs"], row["finishedAtNs"])
        ):
            raise ValueError("Pod attempt timestamp is in the future")
        with ExitStack() as stack:
            counters: Document = {}
            roots = {}
            for node, path in bound.node_paths.items():
                metric, root = stack.enter_context(
                    observation.node_scope(path, bound.nodes[node]["cgroupIdentity"], elapsed)
                )
                counters[node] = metric
                roots[node] = root
            scopes = {node: observation.container_scopes(root) for node, root in roots.items()}
            containers, unattributed = _container_samples(scopes, rows, elapsed)
        host = {
            "memAvailableBytes": host_observation.mem_available(),
            "elapsedNs": elapsed(),
        }
        filesystems = observation.observe_filesystems(
            bound.store_paths, bound.stores, bound.provenance["hostId"]
        )
        disk_elapsed = elapsed()
        tooling = {
            key: {**metric, "elapsedNs": elapsed()}
            for key, metric in observation.observe_tooling(request, bound.tooling_ids).items()
        }
        observation.verify_incarnation(
            target, bound.kubeconfig, bound.owner["incarnation"], check_timeout
        )
        self.provider.commands.remaining_timeout()
        if (
            host_observation.host_id() != bound.provenance["hostId"]
            or self.owned_state(target) != bound.owner
        ):
            raise failure.IdentityMismatch("Host or consumer ownership changed during sample")
        finished = elapsed()
        if abs(time.time_ns() - (window_start_ns + finished)) > SECOND:
            raise ValueError("Host wall clock changed relative to monotonic collection time")
        return {
            "startedElapsedNs": started,
            "finishedElapsedNs": finished,
            "nodes": counters,
            "containers": containers,
            "unattributedRuntimeScopes": unattributed,
            "tooling": tooling,
            "host": host,
            "diskElapsedNs": disk_elapsed,
            "filesystems": filesystems,
            "initOverlap": init_overlap(containers, counters),
        }

    def physical_paths(self, target: Target, endpoint: str, request: Document) -> dict[str, Path]:
        stores = self.provider.physical_engine(target, endpoint)
        bootstrap.verify_stores(request, None, stores)
        result = {
            f"account/{item['id']}": host_observation.ordinary_path(item["path"])
            for item in request["disk"]
        }
        result.update(
            {
                f"engine/{key}/{index}": path
                for key, paths in stores.items()
                for index, path in enumerate(paths)
            }
        )
        return result

    def _nodes(
        self, target: Target, owner: Document, cold: Document
    ) -> tuple[Document, dict[str, Path]]:
        journals = bounded_docker.read_journals(bootstrap.artifact_path(target, "bounded-docker"))
        bootstrap.verify_journals(target, owner, journals)
        if (
            journals != cold["nodes"]
            or {item["name"]: item["id"] for item in journals} != owner["nodeIds"]
        ):
            raise failure.IdentityMismatch("Cold-bootstrap node journals changed")
        self.provider.check_allocatable(cold["allocatable"], target, owner["incarnation"])
        node_evidence, node_paths = self.provider.node_observations(target, journals)
        nodes = {
            name: {key: metric[key] for key in ("id", "startedAt", "cgroupIdentity")}
            for name, metric in node_evidence.items()
        }
        if (
            nodes.keys() != owner["nodeIds"].keys()
            or node_paths.keys() != nodes.keys()
            or any(
                any(cold["kernelEvidence"][name][key] != value for key, value in node.items())
                for name, node in nodes.items()
            )
        ):
            raise failure.IdentityMismatch("Node lifetime differs from cold bootstrap")
        return nodes, node_paths

    def collect(  # noqa: PLR0913  Preserve the keyword-only collection and accounting contract.
        self,
        target: Target,
        request: Document,
        host_id: str,
        *,
        duration: int,
        interval: int,
        write: Callable[[Document], None],
        charge_baseline: Document | None = None,
    ) -> Document:
        window = _Window(duration, interval, write)
        phase = "preflight"
        try:
            check_window(duration, interval)
            with operation_limit(IDENTITY_TIMEOUT):
                measurement = self.bind(target, request, host_id)
            phase = "sampling"
            with operation_limit(duration + SAMPLING_GRACE):
                self._window(target, request, measurement, window)
            phase = "final-identity"
            with operation_limit(IDENTITY_TIMEOUT):
                final = self.bind(target, request, host_id)
                if (
                    final.owner != measurement.owner
                    or final.nodes != measurement.nodes
                    or final.stores != measurement.stores
                    or final.provenance != measurement.provenance
                    or final.kubeconfig != measurement.kubeconfig
                ):
                    raise failure.IdentityMismatch(
                        "Target or store changed since the collection baseline"
                    )
                tooling_after = observation.tooling_endpoint(request, measurement.tooling_ids)
            return _result(
                window,
                measurement.initial_tooling if charge_baseline is None else charge_baseline,
                tooling_after,
                setup=charge_baseline is not None,
            )
        except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001  Keep sanitized partial evidence.
            summary = summarize(window.samples, window.interval, window_start_ns=window.start)
            return {
                **summary,
                "state": "incomplete",
                "failure": failure.evidence(error, phase, "invalid-observation"),
            }

    def _window(
        self,
        target: Target,
        request: Document,
        measurement: Measurement,
        window: _Window,
    ) -> None:
        origin = time.monotonic_ns()
        window.start = time.time_ns()
        wall_start, interval, duration = window.start, window.interval, window.duration
        write, samples = window.write, window.samples

        def elapsed() -> int:
            return time.monotonic_ns() - origin

        write(
            {
                "record": "window",
                **measurement.provenance,
                "windowStartUnixNs": wall_start,
                "requestedDurationSeconds": duration,
                "intervalSeconds": interval,
            }
        )
        for due in (*range(0, duration, interval), duration):
            delay = due - elapsed() / SECOND
            if delay > 0:
                time.sleep(delay)
            if elapsed() - due * SECOND > interval * SECOND:
                raise TimeoutError("Scheduled sample became stale")
            frame = self.sample(target, request, measurement, elapsed, wall_start, interval)
            write({"record": "sample", "index": len(samples), **frame})
            samples.append(frame)
            if frame["finishedElapsedNs"] - frame["startedElapsedNs"] > interval * SECOND:
                raise TimeoutError("Sample exceeds the declared collection interval")


def _container_samples(
    scopes: dict[str, dict[str, Path]], rows: list[Document], elapsed: Callable[[], int]
) -> tuple[list[Document], list[Document]]:
    containers = []
    for row in rows:
        cgroup = scopes[row["node"]].get(row["containerId"])
        metric = (
            cgroup_sample(cgroup, elapsed, with_population=True) if cgroup is not None else None
        )
        counter_state = (
            "observed"
            if metric is not None
            else "kernel-counter-unavailable"
            if cgroup is not None
            else "scope-unavailable"
            if row["containerId"] is not None
            else "attempt-unavailable"
        )
        containers.append({**row, "counters": metric, "counterState": counter_state})
    attributed = {(row["node"], row["containerId"]) for row in rows}
    unattributed = [
        {
            "node": node,
            "scopeId": reference,
            "attributionState": "unavailable",
            "counters": cgroup_sample(path, elapsed, with_population=True),
        }
        for node, node_scopes in scopes.items()
        for reference, path in sorted(node_scopes.items())
        if (node, reference) not in attributed
    ]
    return containers, unattributed


def _result(
    window: _Window,
    baseline: Document,
    tooling_after: Document,
    *,
    setup: bool,
) -> Document:
    charge_origin = min((item["elapsedNs"] for item in baseline.values()), default=0)
    charge_limit = (
        2 * IDENTITY_TIMEOUT
        + window.duration
        + SAMPLING_GRACE
        + (RECEIPT_SETUP_TIMEOUT if setup else 0)
    )
    charge = {
        key: {
            **summarize_cgroup(
                [
                    {**metric, "elapsedNs": metric["elapsedNs"] - charge_origin}
                    if metric is not None
                    else None
                    for metric in (before, tooling_after.get(key))
                ],
                max_gap_ns=charge_limit * SECOND,
            ),
            "cpuLimitMillicores": before["cpuLimitMillicores"],
            "memoryLimitBytes": before["memoryLimitBytes"],
        }
        for key, before in baseline.items()
    }
    summary = summarize(window.samples, window.interval, window_start_ns=window.start)
    if (
        charge.keys() != tooling_after.keys()
        or not charge
        or any(metric["state"] != "observed" for metric in charge.values())
    ):
        summary["state"] = "incomplete"
        summary["reasons"] = sorted([*summary["reasons"], "collector-tooling-charge-incomplete"])
    return {
        **summary,
        "windowEndElapsedNs": window.samples[-1]["finishedElapsedNs"],
        "collectorToolingChargeElapsedFrom": "first-tooling-observation",
        "collectorToolingCharge": charge,
    }
