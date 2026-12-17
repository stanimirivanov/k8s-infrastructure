"""Bound the controller and Pod text emitted for a failed rollout."""

import re
from typing import Any, TypeGuard

_POD_LIMIT = 10
_REASON_LIMIT = 160
URL_CREDENTIALS = re.compile(r"(https?://)[^/@\s]+@", re.IGNORECASE)
TOKEN = re.compile(r"(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})")


def mapping(value: Any) -> dict[str, Any]:
    """Return an external object mapping or an empty diagnostic view."""
    return value if isinstance(value, dict) else {}


def compact_message(value: Any, limit: int = 400) -> str:
    """Return bounded, redacted, single-line diagnostic text."""
    text = value if isinstance(value, str) else "unavailable"
    message = " ".join(text.split())
    message = "".join(char for char in message if char.isprintable())
    message = URL_CREDENTIALS.sub(r"\1[redacted]@", message)
    message = TOKEN.sub("[redacted]", message)
    if len(message) <= limit:
        return message
    if limit <= 3:
        return "." * max(0, limit)
    return message[: limit - 3] + "..."


def _valid_count(value: object) -> TypeGuard[int]:
    return type(value) is int and 0 <= value <= 2**31 - 1


def _replicas(value: object) -> str:
    return str(value) if _valid_count(value) else "unavailable"


def _reasons(containers: list[dict[str, Any]]) -> str:
    reasons: dict[str, None] = {}
    for container in containers:
        for details in mapping(container.get("state")).values():
            reason = mapping(details).get("reason")
            if isinstance(reason, str) and reason.strip():
                reasons[compact_message(reason, _REASON_LIMIT)] = None
                combined = ",".join(reasons)
                if len(combined) > _REASON_LIMIT:
                    return compact_message(combined, _REASON_LIMIT)
    return ",".join(reasons) or "none"


def pod_summary(value: dict[str, Any]) -> str:
    """Return concise readiness and restart evidence for one Pod."""
    metadata = mapping(value.get("metadata"))
    status = mapping(value.get("status"))
    containers = status.get("containerStatuses", [])
    if not isinstance(containers, list):
        containers = []
    valid_containers = [item for item in containers if isinstance(item, dict)]
    ready = sum(item.get("ready") is True for item in valid_containers)
    counts = (item.get("restartCount") for item in valid_containers)
    restarts = sum(count for count in counts if _valid_count(count))
    name = compact_message(metadata.get("name", "unknown"), 80)
    phase = compact_message(status.get("phase", "Unknown"), 32)
    return (
        f"Pod {name}: phase={phase}, ready={ready}/{len(valid_containers)}, "
        f"restarts={restarts}, reason={_reasons(valid_containers)}"
    )


def workload_summary(
    kind: str, name: str, workload: dict[str, Any] | None, pods: dict[str, Any] | None
) -> list[str]:
    """Report one controller and a bounded prefix of its valid Pod summaries."""
    kind = compact_message(kind, 32)
    name = compact_message(name, 80)
    lines = []
    if workload is None:
        lines.append(f"{kind.title()} {name}: status unavailable")
    else:
        spec = mapping(workload.get("spec"))
        status = mapping(workload.get("status"))
        lines.append(
            f"{kind.title()} {name}: desired={_replicas(spec.get('replicas', 1))}, "
            f"updated={_replicas(status.get('updatedReplicas', 0))}, "
            f"ready={_replicas(status.get('readyReplicas', 0))}, "
            f"available={_replicas(status.get('availableReplicas', status.get('currentReplicas', 0)))}"
        )

    items = mapping(pods).get("items")
    count = 0
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                count += 1
                if count <= _POD_LIMIT:
                    lines.append(pod_summary(item))
    if not count:
        lines.append(f"Pods for {name}: status unavailable")
    elif count > _POD_LIMIT:
        lines.append(f"Omitted {count - _POD_LIMIT} Pod summaries")
    return lines
