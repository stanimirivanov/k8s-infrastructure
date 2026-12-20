"""Project bounded Kubernetes declarations and attempt histories."""

import re
from collections.abc import Iterator
from datetime import datetime

from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ._model import SECOND, Document

integer = admission.integer
POD_LIMIT = 256
ATTEMPT_LIMIT = 512
SCOPE_LIMIT = 4096
API_LIMIT = 8 * 1024**2
ID = re.compile(r"[0-9a-f]{64}")
UID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
POD_SLICE = re.compile(r"kubepods(?:-(?:burstable|besteffort))?(?:-pod[a-f0-9_]+)?\.slice")
SCOPE = re.compile(r"cri-containerd-([0-9a-f]{64})\.scope")
CONTAINERS = (
    ("app", "containers", "containerStatuses"),
    ("init", "initContainers", "initContainerStatuses"),
    ("ephemeral", "ephemeralContainers", "ephemeralContainerStatuses"),
)


def token(value: object, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise ValueError("Malformed resource observation identity")
    return value


def api_timestamp(value: object) -> int:
    if (
        not isinstance(value, str)
        or re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z", value) is None
    ):
        raise ValueError("Malformed Kubernetes attempt timestamp")
    whole, _, fraction = value[:-1].partition(".")
    stamp = datetime.fromisoformat(whole + "+00:00")
    return int(stamp.timestamp()) * SECOND + int(fraction.ljust(9, "0"))


def attempt(state: Document, status_id: str | None) -> Document:
    if len(state) != 1 or next(iter(state)) not in {"running", "terminated", "waiting"}:
        raise ValueError("Invalid Kubernetes attempt state")
    kind, value = next(iter(state.items()))
    if kind == "waiting":
        return {"state": "waiting", "containerId": None, "startedAtNs": None, "finishedAtNs": None}
    reference = value.get("containerID") or status_id
    # Kubelet may synthesize a termination record with zero (JSON null) times.
    started_at, finished_at = value.get("startedAt"), value.get("finishedAt")
    started = api_timestamp(started_at) if kind == "running" or started_at is not None else None
    finished = (
        api_timestamp(finished_at) if kind == "terminated" and finished_at is not None else None
    )
    if started is not None and finished is not None and finished < started:
        raise ValueError("Kubernetes attempt ended before it started")
    return {
        "state": kind,
        "containerId": token((reference or "").removeprefix("containerd://"), ID)
        if isinstance(reference, str) and reference.startswith("containerd://")
        else None,
        "startedAtNs": started,
        "finishedAtNs": finished,
    }


def pod_attempts(payload: Document, nodes: set[str], *, window_start_ns: int) -> list[Document]:
    """Project only scheduled Pod identity, declarations and current/last attempt status."""
    items = payload.get("items")
    if (
        not isinstance(items, list)
        or len(items) > POD_LIMIT
        or payload.get("metadata", {}).get("continue")
    ):
        raise ValueError("Pod inventory missing or exceeds collection bound")
    rows: list[Document] = []
    seen_ids: set[str] = set()
    for row in _scheduled(items, nodes):
        finished = row["finishedAtNs"]
        if finished is not None and finished + SECOND <= window_start_ns:
            continue
        container_id = row["containerId"]
        if container_id is not None:
            if container_id in seen_ids:
                raise ValueError("Duplicate container attempt identity")
            seen_ids.add(container_id)
        rows.append(row)
        if len(rows) > ATTEMPT_LIMIT:
            raise ValueError("Container inventory exceeds collection bound")
    return rows


def _scheduled(items: list[Document], nodes: set[str]) -> Iterator[Document]:
    seen_pods: set[str] = set()
    for pod in items:
        spec = pod["spec"]
        node = spec.get("nodeName")
        if not node:
            continue
        if node not in nodes:
            raise ValueError("Pod inventory contains an unexpected node")
        meta, status = pod["metadata"], pod.get("status", {})
        uid = token(meta["uid"], UID)
        if uid in seen_pods:
            raise ValueError("Duplicate Pod incarnation")
        seen_pods.add(uid)
        location = {
            "podUid": uid,
            "podName": token(meta["name"], NAME),
            "namespace": token(meta["namespace"], NAME),
            "node": node,
        }
        yield from _pod_rows(spec, status, location)


def _pod_rows(spec: Document, status: Document, location: Document) -> Iterator[Document]:
    for kind, declarations, statuses in CONTAINERS:
        declared = spec.get(declarations, [])
        names = [token(container["name"], NAME) for container in declared]
        reported = status.get(statuses, [])
        by_name = {container["name"]: container for container in reported}
        if (
            len(by_name) != len(reported)
            or len(names) != len(set(names))
            or not by_name.keys() <= set(names)
        ):
            raise ValueError("Inconsistent container inventory")
        for name, declaration in zip(names, declared, strict=True):
            record = by_name.get(name)
            restart, selected = _statuses(record)
            for item in selected:
                yield {
                    **location,
                    **item,
                    "containerName": name,
                    "kind": kind,
                    "restartableInit": kind == "init"
                    and declaration.get("restartPolicy") == "Always",
                    "restartCount": restart,
                }


def _statuses(record: Document | None) -> tuple[int | None, list[Document]]:
    selected = []
    restart = None
    if record:
        restart = integer(record.get("restartCount"))
        if record.get("state"):
            selected.append(attempt(record["state"], record.get("containerID")))
        if record.get("lastState"):
            selected.append(attempt(record["lastState"], None))
    if not selected:
        selected.append(
            {
                "state": "missing-status",
                "containerId": None,
                "startedAtNs": None,
                "finishedAtNs": None,
            }
        )
    return restart, selected
