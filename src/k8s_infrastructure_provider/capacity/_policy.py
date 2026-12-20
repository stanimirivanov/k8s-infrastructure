"""Pure scheduler-envelope policy for Docker-capped kind nodes.

Kubelet reports machine capacity even inside a capped kind container. Account for
that inaccessible capacity using systemReserved; kubeReserved and memory eviction
then leave real headroom inside the container. Never rewrite Node status.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from .. import quantity  # noqa: TID252  Use the selected archive.

type Document = dict[str, Any]

CPU_HEADROOM_M = 250
MEMORY_HEADROOM = 512 * 1024**2
EVICTION_MEMORY = 100 * 1024**2
POLICY = "isolated-kind-allocatable.v1"


class AllocatableMismatch(ValueError):
    """Valid observations whose scheduling envelope has not converged."""


def envelope(budget: Document) -> dict[str, int]:
    """Calculate the exact envelope for all Pods, including system Pods.

    Reserve capacity for node daemons and memory eviction first.
    """
    cpu = budget.get("cpus")
    memory = budget.get("memoryBytes")
    if type(cpu) is not int or type(memory) is not int:
        raise ValueError("Node budget must use integer CPUs and bytes")
    if cpu * 1000 <= CPU_HEADROOM_M or memory <= MEMORY_HEADROOM + EVICTION_MEMORY:
        raise ValueError("Node budget leaves no Pod scheduling capacity")
    return {
        "cpuMillicores": cpu * 1000 - CPU_HEADROOM_M,
        "memoryBytes": memory - MEMORY_HEADROOM - EVICTION_MEMORY,
    }


def reservations(capacity: Document, budget: Document) -> dict[str, dict[str, str]]:
    """Exclude host-only resources before reserving genuine in-container headroom."""
    envelope(budget)
    cpu = quantity(capacity.get("cpu"), cpu=True)
    memory = quantity(capacity.get("memory"))
    if cpu < budget["cpus"] * 1000 or memory < budget["memoryBytes"]:
        raise ValueError("Reported machine capacity is smaller than the enforced node budget")
    return {
        "systemReserved": {
            "cpu": f"{cpu - budget['cpus'] * 1000}m",
            "memory": str(memory - budget["memoryBytes"]),
        },
        "kubeReserved": {"cpu": f"{CPU_HEADROOM_M}m", "memory": str(MEMORY_HEADROOM)},
    }


def kubelet_configuration(current: Document, capacity: Document, budget: Document) -> Document:
    """Return a replacement config for the reviewed reservation policy.

    Exact existing reservations are idempotent. A different engine size
    or reservation requires explicit review. Preserve unrelated settings
    and the default disk eviction thresholds.
    """
    if (
        not isinstance(current, dict)
        or current.get("kind") != "KubeletConfiguration"
        or current.get("apiVersion") != "kubelet.config.k8s.io/v1beta1"
    ):
        raise ValueError("Unexpected kubelet configuration")
    desired = reservations(capacity, budget)
    for key, value in desired.items():
        if current.get(key) not in (None, {}, value):
            raise ValueError("Foreign kubelet reservations; explicit compatibility review required")
    if (
        current.get("enforceNodeAllocatable", ["pods"]) != ["pods"]
        or current.get("cgroupsPerQOS", True) is not True
    ):
        raise ValueError("Unsupported kubelet allocatable enforcement")
    if (
        current.get("reservedSystemCPUs")
        or current.get("evictionSoft")
        or current.get("cpuManagerPolicy", "none") != "none"
        or current.get("memoryManagerPolicy", "None") != "None"
    ):
        raise ValueError("Foreign kubelet resource management policy")
    eviction = current.get("evictionHard")
    if eviction is None:
        eviction = {
            "memory.available": "100Mi",
            "nodefs.available": "10%",
            "nodefs.inodesFree": "5%",
            "imagefs.available": "15%",
        }
    if not isinstance(eviction, dict) or eviction.get("memory.available", "100Mi") != "100Mi":
        raise ValueError("Unexpected kubelet memory eviction threshold")
    result = copy.deepcopy(current)
    result.update(desired)
    result.update(enforceNodeAllocatable=["pods"], cgroupsPerQOS=True)
    result["evictionHard"] = {**eviction, "memory.available": "100Mi"}
    return result


def verify_allocatable(status: Document, budget: Document) -> dict[str, Any]:
    """Check exact CPU and memory allocatable and a valid Pod count."""
    capacity = status.get("capacity", {})
    reservations(capacity, budget)
    observed = status.get("allocatable", {})
    expected = envelope(budget)
    if (
        quantity(observed.get("cpu"), cpu=True) != expected["cpuMillicores"]
        or quantity(observed.get("memory")) != expected["memoryBytes"]
    ):
        raise AllocatableMismatch(
            "Node allocatable differs from capped envelope; preview explicit capacity repair"
        )
    if not re.fullmatch(r"[1-9][0-9]{0,3}", str(observed.get("pods", ""))):
        raise ValueError("Node Pod capacity is invalid")
    return {
        "rawMachineCapacity": {key: capacity[key] for key in ("cpu", "memory")},
        "schedulerEnvelope": expected,
        "capacityPolicy": POLICY,
    }


def pod_requests(pod: Document) -> dict[str, int]:
    """Conservative request accounting for the initial foundation-only repair.

    Traditional init containers run sequentially: use the maximum of application
    sums and each init request, then add Pod overhead. Advanced resize, Pod-level
    resources and restartable init sidecars require a separate reviewed repair
    path, rather than guessing their scheduling semantics.
    """
    spec = pod.get("spec", {})
    if (
        spec.get("resources")
        or pod.get("status", {}).get("resize")
        or any(c.get("restartPolicy") == "Always" for c in spec.get("initContainers", []))
    ):
        raise ValueError("Unsupported Pod resource/resize policy during capacity repair")
    result = {}
    for resource in ("cpu", "memory"):

        def request(value: object, *, is_cpu: bool = resource == "cpu") -> int:
            return quantity(value, cpu=is_cpu, allow_zero=True)

        app = sum(
            request(c.get("resources", {}).get("requests", {}).get(resource, "0"))
            for c in spec.get("containers", [])
        )
        initial = max(
            (
                request(c.get("resources", {}).get("requests", {}).get(resource, "0"))
                for c in spec.get("initContainers", [])
            ),
            default=0,
        )
        result[resource] = max(app, initial) + request(spec.get("overhead", {}).get(resource, "0"))
    return result


__all__ = [
    "CPU_HEADROOM_M",
    "EVICTION_MEMORY",
    "MEMORY_HEADROOM",
    "POLICY",
    "AllocatableMismatch",
    "envelope",
    "kubelet_configuration",
    "pod_requests",
    "quantity",
    "reservations",
    "verify_allocatable",
]
