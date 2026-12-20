"""Inspect desired state even when controllers have no Pods."""

import json
from collections.abc import Callable
from typing import Any

_NAMESPACES = {"kube-system", "local-path-storage", "cert-manager", "cnpg-system", "cilium-secrets"}
_CONTROLLERS = (
    "deployments,statefulsets,daemonsets,replicasets,replicationcontrollers,jobs,cronjobs"
)


def foundation_pods(kubectl: Callable[[list[str]], str]) -> list[dict[str, Any]]:
    """Refuse consumer controllers and active Pods before returning Pods to budget."""

    def inventory(resources: str) -> list[dict[str, Any]]:
        output = kubectl(["--request-timeout=30s", "get", resources, "-A", "-o", "json"])
        items = json.loads(output).get("items")
        if not isinstance(items, list):
            raise ValueError("Incomplete workload inventory; capacity repair refused")
        return items

    def consumer(item: dict[str, Any]) -> bool:
        return item.get("metadata", {}).get("namespace") not in _NAMESPACES

    if any(map(consumer, inventory(_CONTROLLERS))):
        raise ValueError(
            "Consumer controllers present; capacity repair needs a reviewed maintenance path"
        )
    active = [
        pod
        for pod in inventory("pods")
        if pod.get("status", {}).get("phase") not in {"Succeeded", "Failed"}
    ]
    if any(map(consumer, active)):
        raise ValueError("Consumer Pods present; initial capacity repair refused")
    return active
