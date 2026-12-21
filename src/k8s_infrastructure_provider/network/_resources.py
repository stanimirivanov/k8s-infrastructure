"""Finite resource policy for the minimal-demo Cilium controllers and probes."""

from __future__ import annotations

from typing import Any

from .. import quantity  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as profiles  # noqa: TID252  Use the selected archive.

type Document = dict[str, Any]

LABEL = profiles.LABEL
ROLE = "k8s-infrastructure.io/role"
MIB = 1024**2
ROLES = ("control-plane", "worker")
CONTROLLERS = ("cilium", "cilium-envoy", "cilium-operator")
INIT = {
    "config": 512,
    "apply-sysctl-overwrites": 512,
    "mount-bpf-fs": 512,
    "clean-cilium-state": 512,
    "install-cni-binaries": 1024,
}
SYSTEM = {
    "control-plane": {"cpu": 700, "memory": 2048 * MIB},
    "worker": {"cpu": 100, "memory": 256 * MIB},
}
SYSTEM_CPU_LIMIT = {"control-plane": 1500, "worker": 500}
EXTRA_MEMORY = 512 * MIB


def resources(cpu_request: int, cpu_limit: int, memory_request: int, memory_limit: int) -> Document:
    """Build Kubernetes requests and limits in millicores and MiB."""
    return {
        "requests": {"cpu": f"{cpu_request}m", "memory": f"{memory_request}Mi"},
        "limits": {"cpu": f"{cpu_limit}m", "memory": f"{memory_limit}Mi"},
    }


MAIN = {
    "cilium": resources(100, 1000, 256, 512),
    "cilium-envoy": resources(50, 500, 64, 128),
    "cilium-operator": resources(50, 500, 128, 256),
}


def pod_bounds(spec: Document) -> Document:
    """Account for serial init, concurrent sidecars, steady containers and overhead."""
    if spec.get("resources") or spec.get("runtimeClassName"):
        raise ValueError("Pod-level resources or RuntimeClass require independent admission review")
    app, init = spec["containers"], spec.get("initContainers", [])
    names = [c["name"] for c in [*app, *init]]
    if not app or len(names) != len(set(names)):
        raise ValueError("Missing or ambiguous Pod container inventory")
    overhead = spec.get("overhead", {})
    if set(overhead) - {"cpu", "memory"}:
        raise ValueError("Unreviewed Pod overhead resource")
    result: Document = {
        "containers": {
            c["name"]: {
                "stage": (
                    "regular"
                    if c in app
                    else "restartable-init"
                    if c.get("restartPolicy") == "Always"
                    else "init"
                ),
                "resources": c.get("resources", {}),
            }
            for c in [*app, *init]
        },
        "overhead": {},
    }
    if any(
        set(budget) - {"cpu", "memory"}
        for c in [*app, *init]
        for budget in c.get("resources", {}).values()
    ):
        raise ValueError("Unreviewed container resource dimension")
    for resource in ("cpu", "memory"):
        is_cpu = resource == "cpu"
        extra = quantity(str(overhead.get(resource, "0")), cpu=is_cpu, allow_zero=True)
        result["overhead"][resource] = extra
        for field in ("requests", "limits"):
            steady, startup = _peak(app, init, resource, field)
            result.setdefault("steady" + field.title(), {})[resource] = steady + extra
            result.setdefault("effective" + field.title(), {})[resource] = (
                max(steady, startup) + extra
            )
    return result


def _peak(app: list[Document], init: list[Document], resource: str, field: str) -> tuple[int, int]:
    is_cpu = resource == "cpu"
    amounts = {}
    for c in [*app, *init]:
        raw = c.get("resources", {}).get(field, {}).get(resource)
        if raw is None:
            raise ValueError(f"Container {c['name']} lacks finite {resource} {field}")
        amounts[c["name"]] = quantity(str(raw), cpu=is_cpu)
        if field == "limits":
            request = c["resources"]["requests"][resource]
            if quantity(str(request), cpu=is_cpu) > amounts[c["name"]]:
                raise ValueError(f"Container {c['name']} {resource} request exceeds limit")
            if c in init and resource == "memory" and quantity(str(request)) != amounts[c["name"]]:
                raise ValueError(f"Initializer {c['name']} must fully request its memory")
    sidecars = 0
    startup = 0
    for c in init:
        amount = amounts[c["name"]]
        startup = max(startup, sidecars + amount)
        if c.get("restartPolicy") == "Always":
            sidecars += amount
    steady = sidecars + sum(amounts[c["name"]] for c in app)
    return steady, startup


def roles_for(name: str) -> tuple[str, ...]:
    """Return the roles running this controller."""
    return ("worker",) if name == "cilium-operator" else ROLES


def selection() -> Document:
    """Describe the reviewed minimal network resource policy."""
    return {
        "main": MAIN,
        "init": {name: resources(100, 1000, memory, memory) for name, memory in INIT.items()},
        "placement": {name: roles_for(name) for name in CONTROLLERS},
        "rollout": "delete-before-replacement-v1",
        "imagePullPolicy": "Never",
        "systemReservation": SYSTEM,
        "systemCPULimitMillicores": SYSTEM_CPU_LIMIT,
        "extraMemoryBytes": EXTRA_MEMORY,
    }


def configure(target: Target, controllers: dict[str, Document]) -> None:
    """Set profile-scoped resources on the pinned chart's exact container inventory."""
    for name, item in controllers.items():
        spec = item["spec"]
        pod = spec["template"]["spec"]
        main = pod["containers"]
        initial = pod.get("initContainers", [])
        expected_main = "cilium-agent" if name == "cilium" else name
        if (
            [c["name"] for c in main] != [expected_main]
            or [c["name"] for c in initial] != (list(INIT) if name == "cilium" else [])
            or any(c.get("restartPolicy") for c in initial)
        ):
            raise ValueError("Minimal-demo Cilium container inventory changed")
        main[0]["resources"] = MAIN[name]
        for c in [*main, *initial]:
            c["imagePullPolicy"] = "Never"
        for c in initial:
            c["resources"] = selection()["init"][c["name"]]
        pod["nodeSelector"] = {
            **pod.get("nodeSelector", {}),
            LABEL: target.consumer,
            **({ROLE: "worker"} if name == "cilium-operator" else {}),
        }
        if item["kind"] == "Deployment":
            spec["strategy"] = {"type": "Recreate"}
        else:
            spec["updateStrategy"] = {"type": "OnDelete"}


def _active_memory(name: str, next_controller: str | None, startup: int, steady: int) -> int:
    if startup - steady > EXTRA_MEMORY:
        raise ValueError(f"{name} initialization exceeds the reviewed memory allowance")
    return startup if name == next_controller else steady


def fixture_bounds(documents: list[Document]) -> dict[str, list[Document]]:
    """Charge each retained probe Pod to its selected role."""
    fixtures: dict[str, list[Document]] = {role: [] for role in ROLES}
    for item in documents:
        if item["kind"] == "Pod":
            spec = item["spec"]
            fixtures[spec["nodeSelector"][ROLE]].append(pod_bounds(spec))
    return fixtures


def stage_fit_with_envelopes(
    envelopes: dict[str, dict[str, int]],
    stages: dict[str, Document],
    *,
    next_controller: str | None = None,
    fixtures: dict[str, list[Document]] | None = None,
) -> Document:
    """Apply scheduler requests and concurrent memory limits on each fixed node."""
    results = {}
    for role, reserved in SYSTEM.items():
        cpu, mem_requests, mem_limits = reserved["cpu"], reserved["memory"], reserved["memory"]
        for name, bounds in stages.items():
            if role not in roles_for(name):
                continue
            cpu += bounds["effectiveRequests"]["cpu"]
            mem_requests += bounds["effectiveRequests"]["memory"]
            startup = bounds["effectiveLimits"]["memory"]
            steady = bounds["steadyLimits"]["memory"]
            mem_limits += _active_memory(name, next_controller, startup, steady)
        for bounds in (fixtures or {}).get(role, []):
            cpu += bounds["effectiveRequests"]["cpu"]
            mem_requests += bounds["effectiveRequests"]["memory"]
            mem_limits += bounds["effectiveLimits"]["memory"]
        limit = envelopes[role]
        if cpu > limit["cpuMillicores"] or max(mem_requests, mem_limits) > limit["memoryBytes"]:
            raise ValueError(f"Cilium startup exceeds the {role} ledger envelope")
        results[role] = {
            "cpuRequestedMillicores": cpu,
            "memoryRequestedBytes": mem_requests,
            "activeMemoryLimitBytes": mem_limits,
            "schedulerEnvelope": limit.copy(),
        }
    return results


def controllers(documents: list[Document]) -> dict[str, Document]:
    """Index exactly the three reviewed controllers."""
    workloads = [item for item in documents if item["kind"] in {"Deployment", "DaemonSet"}]
    named = {item["metadata"]["name"]: item for item in workloads}
    if (
        set(named) != set(CONTROLLERS)
        or len(workloads) != len(CONTROLLERS)
        or any(
            named[name]["kind"] != ("Deployment" if name == "cilium-operator" else "DaemonSet")
            for name in CONTROLLERS
        )
    ):
        raise ValueError("Unexpected network controller inventory")
    return named


def rendered_bounds_with_envelopes(
    envelopes: dict[str, dict[str, int]], documents: list[Document]
) -> Document:
    """Validate every initial startup stage and one later replacement without surge."""
    accounted: dict[str, Document] = {}
    stages = {}
    workloads = controllers(documents)
    for name in CONTROLLERS:
        pod = workloads[name]["spec"]["template"]["spec"]
        accounted[name] = pod_bounds(pod)
        stages[name] = stage_fit_with_envelopes(envelopes, accounted, next_controller=name)
    return {
        "pods": accounted,
        "startupByController": stages,
        "oneReplacementByController": {
            name: stage_fit_with_envelopes(envelopes, accounted, next_controller=name)
            for name in CONTROLLERS
        },
        "systemReservation": SYSTEM,
        "systemCPULimitMillicores": SYSTEM_CPU_LIMIT,
    }


def normalized(bounds: Document) -> Document:
    """Compare every individual resource family after API quantity normalization."""
    return {
        **bounds,
        "containers": {
            name: {
                "stage": container["stage"],
                "resources": {
                    field: {
                        key: quantity(str(value), cpu=key == "cpu") for key, value in budget.items()
                    }
                    for field, budget in container["resources"].items()
                },
            }
            for name, container in bounds["containers"].items()
        },
    }


def required_images(
    controllers: dict[str, Document], fixtures: list[Document]
) -> dict[str, list[str]]:
    """Group the required immutable images by node role."""
    images: dict[str, set[str]] = {role: set() for role in ROLES}
    for name, item in controllers.items():
        pod = item["spec"]["template"]["spec"]
        for role in roles_for(name):
            images[role].update(
                c["image"] for c in [*pod.get("initContainers", []), *pod["containers"]]
            )
    for item in fixtures:
        if item["kind"] == "Pod":
            pod = item["spec"]
            images[pod["nodeSelector"][ROLE]].update(c["image"] for c in pod["containers"])
    return {role: sorted(refs) for role, refs in images.items()}
