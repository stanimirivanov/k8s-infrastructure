"""Observe the admitted foundation, controller generations and bounded fixtures."""

import json
from collections import Counter
from dataclasses import dataclass

from .. import contains, reference  # noqa: TID252  Use the selected archive.
from ..cold_start import Bootstrap  # noqa: TID252  Use the selected archive.
from ..cold_start import compat as cold  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..network import Network, resources  # noqa: TID252  Use the selected archive.
from ..network import compat as cni  # noqa: TID252  Use the selected archive.
from ._pods import Document, completed_containers, owner_uid, verify_pod_authority

type Reference = tuple[str, str, str | None]
type Controllers = dict[str, Document]
STATIC_PODS = ("etcd", "kube-apiserver", "kube-controller-manager", "kube-scheduler")
FOUNDATION: dict[Reference, int] = {
    ("Deployment", "coredns", "kube-system"): 2,
    ("Deployment", "local-path-provisioner", "local-path-storage"): 1,
}
_BUDGETS = {
    **cold.foundation.CONTROL_PLANE,
    "coredns": cold.foundation.COREDNS,
    "local-path-provisioner": cold.foundation.PROVISIONER,
}


def check_foundation_bounds(requested: Document, limits: Document | None = None) -> None:
    """Verify observed requests against the approved system budget."""
    total = sum(budget["cpu"] for budget in requested.values())
    allowance = sum(budget["cpu"] for budget in resources.SYSTEM.values())
    if total > allowance:
        raise ValueError(
            f"Stock foundation CPU requests total {total}m; system allowance is {allowance}m"
        )
    pending = requested["unassigned"]
    for role, budget in resources.SYSTEM.items():
        if any(requested[role][key] + pending[key] > limit for key, limit in budget.items()):
            raise ValueError(
                f"Observed or pending foundation requests exceed the {role} system allowance"
            )
        if limits is not None and (
            limits[role]["cpu"] + limits["unassigned"]["cpu"] > resources.SYSTEM_CPU_LIMIT[role]
            or limits[role]["memory"] + limits["unassigned"]["memory"] > budget["memory"]
        ):
            raise ValueError(
                f"Observed or pending foundation limits exceed the {role} system allowance"
            )


def _owners(
    controllers: list[Document],
    installed: set[str],
    labels: dict[str, str],
    additional: dict[Reference, str],
) -> tuple[set[str], set[str]]:
    foundation_ids: set[str] = set()
    network_ids: set[str] = set()
    additional_ids: set[str] = set()
    for item in controllers:
        key = reference(item)
        meta = item["metadata"]
        if meta.get("deletionTimestamp"):
            raise ValueError("Terminating controller in the disposable target")
        if key in FOUNDATION and item["spec"]["replicas"] == FOUNDATION[key]:
            foundation_ids.add(meta["uid"])
        elif (
            key[1] in installed
            and key[2] == "kube-system"
            and all(meta.get("labels", {}).get(k) == v for k, v in labels.items())
        ):
            network_ids.add(meta["uid"])
        elif key in additional and meta["uid"] == additional[key]:
            additional_ids.add(meta["uid"])
        else:
            raise ValueError("Unexpected controller in otherwise disposable Cilium target")
    if (
        len(foundation_ids) != len(FOUNDATION)
        or len(network_ids) != len(installed)
        or additional_ids != set(additional.values())
    ):
        raise ValueError("Incomplete foundation or staged Cilium controller inventory")
    network_ids.update(additional_ids)
    return foundation_ids, network_ids


def _placement(target: Target, pod: Document, foundation_ids: set[str]) -> tuple[str, str]:
    meta, spec = pod["metadata"], pod["spec"]
    ns, name = meta["namespace"], meta["name"]
    node = spec.get("nodeName")
    role = node.removeprefix(f"{target.name}-") if node else "unassigned"
    component = name.removesuffix(f"-{target.name}-control-plane")
    if (
        ns == "kube-system"
        and component in STATIC_PODS
        and node == f"{target.name}-control-plane"
        and meta.get("annotations", {}).get("kubernetes.io/config.mirror")
    ):
        pass
    elif owner_uid(pod) not in foundation_ids:
        raise ValueError("Unexpected Pod in otherwise disposable Cilium target")
    elif spec.get("nodeSelector", {}).get(resources.ROLE) != "worker" or role not in {
        "worker",
        "unassigned",
    }:
        raise ValueError("Foundation add-on is not fixed to its reviewed worker placement")
    else:
        role = "worker"
        component = spec["containers"][0]["name"]
    return component, role


def _system_pod(target: Target, pod: Document, foundation_ids: set[str]) -> Document:
    component, role = _placement(target, pod, foundation_ids)
    meta, spec = pod["metadata"], pod["spec"]
    node = spec.get("nodeName")
    statuses = pod.get("status", {})
    if (
        role not in resources.ROLES
        or (node and node != f"{target.name}-{role}")
        or meta.get("deletionTimestamp")
        or statuses.get("phase") in {"Failed", "Succeeded", "Unknown"}
        or any(
            c.get("restartCount") != 0
            for c in [
                *statuses.get("initContainerStatuses", []),
                *statuses.get("containerStatuses", []),
            ]
        )
    ):
        raise ValueError("Foundation Pod has failed, restarted, terminated or changed placement")
    bounds = resources.pod_bounds(spec)
    budget = _BUDGETS.get(component)
    expected_resources = cold.foundation.resources(budget) if budget else None
    wanted = {"containers": [{"name": component, "resources": expected_resources}]}
    if (
        expected_resources is None
        or spec.get("ephemeralContainers")
        or resources.normalized(bounds) != resources.normalized(resources.pod_bounds(wanted))
    ):
        raise ValueError(
            f"Foundation component {component} differs from the reviewed finite budget"
        )
    return {
        "component": component,
        "role": role,
        "requests": bounds["effectiveRequests"],
        "limits": bounds["effectiveLimits"],
        "containers": [
            {"name": c["name"], "resources": c.get("resources", {})}
            for c in [*spec.get("initContainers", []), *spec["containers"]]
        ],
        "overhead": spec.get("overhead", {}),
    }


def _sum(inventory: list[Document], field: str) -> Document:
    totals = {role: {"cpu": 0, "memory": 0} for role in (*resources.ROLES, "unassigned")}
    for item in inventory:
        for key in ("cpu", "memory"):
            totals[item["role"]][key] += item[field][key]
    return totals


def _container_images(spec: Document) -> dict[str, str]:
    return {c["name"]: c["image"] for c in [*spec.get("initContainers", []), *spec["containers"]]}


def _evidence(pod: Document, template: Document, bounds: Document, staged: Document) -> Document:
    spec = pod["spec"]
    verify_pod_authority(template, spec)
    return {
        "uid": pod["metadata"]["uid"],
        "containerEvidence": completed_containers(pod, bounds, staged[spec["nodeName"]]),
    }


def _controller_pod(
    target: Target, pod: Document, controller: str, template: Document, accounted: Document
) -> tuple[str, Document]:
    spec = pod["spec"]
    node = spec.get("nodeName", "")
    role = node.removeprefix(f"{target.name}-")
    actual = resources.pod_bounds(spec)
    if (
        pod["metadata"].get("deletionTimestamp")
        or spec.get("ephemeralContainers")
        or role not in resources.roles_for(controller)
        or node != f"{target.name}-{role}"
        or _container_images(spec) != _container_images(template)
        or any(
            c.get("imagePullPolicy") != "Never"
            for c in [*spec.get("initContainers", []), *spec["containers"]]
        )
        or resources.normalized(actual) != resources.normalized(accounted)
    ):
        raise ValueError("Installed Cilium Pod resources, placement or image selection drifted")
    return f"{controller}/{role}", actual


@dataclass
class Inventory:
    """Bind all kubectl reads to the lifecycle used to create the nodes."""

    network: Network
    bootstrap: Bootstrap

    def __post_init__(self) -> None:
        """Forbid a continuation through a different checkout or runtime."""
        if (
            self.network.lifecycle is not self.bootstrap.lifecycle
            or self.network.assets.root != self.bootstrap.root
        ):
            raise ValueError("Network and bootstrap require the same provider source")

    def list_resources(self, target: Target, names: str) -> list[Document]:
        """Read a cluster-wide list using the target-bound kubectl adapter."""
        items: list[Document] = json.loads(
            self.network.kube(target, ["get", names, "-A", "-o", "json"])
        )["items"]
        return items

    def foundation(
        self,
        target: Target,
        installed: set[str],
        fixture_uids: set[str],
        selection_digest: str,
        *,
        additional: dict[Reference, str] | None = None,
    ) -> Document:
        """Exclude only admitted controller trees and identified neutral fixtures."""
        if self.list_resources(target, "persistentvolumeclaims,persistentvolumes"):
            raise ValueError("Existing persistent storage prevents disposable Cilium qualification")
        controllers = self.list_resources(
            target, "deployments,daemonsets,statefulsets,jobs,cronjobs,replicationcontrollers"
        )
        foundation_ids, network_ids = _owners(
            controllers, installed, cni.ownership_labels(target, selection_digest), additional or {}
        )
        for replica in self.list_resources(target, "replicasets"):
            uid = owner_uid(replica)
            if uid in foundation_ids:
                foundation_ids.add(replica["metadata"]["uid"])
            elif uid in network_ids:
                network_ids.add(replica["metadata"]["uid"])
            else:
                raise ValueError("Unowned ReplicaSet in disposable Cilium target")
        inventory = [
            _system_pod(target, pod, foundation_ids)
            for pod in self.list_resources(target, "pods")
            if owner_uid(pod) not in network_ids and pod["metadata"]["uid"] not in fixture_uids
        ]
        counts = Counter(item["component"] for item in inventory)
        if counts != {**dict.fromkeys(STATIC_PODS, 1), "local-path-provisioner": 1, "coredns": 2}:
            raise ValueError(
                "Incomplete foundation Pod inventory or unexpected replacement overlap"
            )
        return {
            "systemRequestsByRole": _sum(inventory, "requests"),
            "systemLimitsByRole": _sum(inventory, "limits"),
            "podInventory": inventory,
        }

    def _installed(self, target: Target, controllers: Controllers) -> dict[str, str]:
        references = list(controllers.values())
        found = self.network.inventory(target, references)
        for expected in references:
            actual = found.get(reference(expected))
            if actual is None or not contains(
                cni.comparable_spec(expected, minimal=True),
                cni.comparable_spec(actual, minimal=True),
            ):
                raise ValueError("Admitted Cilium controller template drifted")
            cni.verify_pod_template(expected, actual)
        uids = {item["metadata"]["uid"]: key[1] for key, item in found.items()}
        for replica in self.list_resources(target, "replicasets"):
            owner = owner_uid(replica)
            if owner is not None and owner in uids:
                uids[replica["metadata"]["uid"]] = uids[owner]
        return uids

    def controller_pods(
        self, target: Target, controllers: Controllers, accounted: Document, staged: Document
    ) -> Document:
        """Recheck the live controller templates, descendants and placed Pods."""
        uids = self._installed(target, controllers)
        evidence: Document = {}
        for pod in self.list_resources(target, "pods"):
            controller = uids.get(owner_uid(pod) or "")
            if controller is None:
                continue
            template = controllers[controller]["spec"]["template"]["spec"]
            key, bounds = _controller_pod(target, pod, controller, template, accounted[controller])
            if key in evidence:
                raise ValueError(
                    "Installed Cilium Pod resources, placement or image selection drifted"
                )
            evidence[key] = _evidence(pod, template, bounds, staged)
        if len(evidence) != sum(len(resources.roles_for(name)) for name in controllers):
            raise ValueError("Cilium rollout did not create exactly the expected placed Pods")
        return evidence

    def fixture_pods(self, target: Target, documents: list[Document], staged: Document) -> Document:
        """Require one unowned, unchanged Pod at each reviewed probe placement."""
        expected = {reference(item): item for item in documents if item["kind"] == "Pod"}
        output = {}
        for item in self.list_resources(target, "pods"):
            key = reference(item)
            if key not in expected:
                continue
            spec = item["spec"]
            template = expected[key]["spec"]
            role = template["nodeSelector"][resources.ROLE]
            bounds = resources.pod_bounds(spec)
            if (
                item["metadata"].get("deletionTimestamp")
                or owner_uid(item) is not None
                or spec.get("nodeName") != f"{target.name}-{role}"
                or [(c["name"], c["image"]) for c in spec["containers"]]
                != [(c["name"], c["image"]) for c in template["containers"]]
                or spec.get("ephemeralContainers")
                or any(c.get("imagePullPolicy") != "Never" for c in spec["containers"])
                or resources.normalized(bounds)
                != resources.normalized(resources.pod_bounds(template))
            ):
                raise ValueError("Installed fixture Pod drifted from the reviewed bounded manifest")
            output[f"{key[2]}/{key[1]}"] = _evidence(item, template, bounds, staged)
        if len(output) != len(expected):
            raise ValueError("Incomplete network fixture placement or lifecycle evidence")
        return output

    def guarded_foundation(
        self, target: Target, receipt: Document, installed: set[str], fixture_uids: set[str]
    ) -> None:
        """Retain the observed basis of a budget refusal."""
        report = self.foundation(target, installed, fixture_uids, receipt["networkSelection"])
        receipt["foundation"] = report
        check_foundation_bounds(report["systemRequestsByRole"], report["systemLimitsByRole"])

    def record_peaks(
        self,
        target: Target,
        journals: list[Document],
        receipt: Document,
        stage: str,
        predicted: Document,
    ) -> None:
        """Bind node peaks and CPU counters to the original lifetime."""
        metrics = self.bootstrap.node_metrics(target, journals)
        receipt.setdefault("kernelEvidenceByStage", {})[stage] = metrics
        previous = receipt["kernelEvidenceByStage"]["pre-cilium"]
        maxima = receipt.setdefault("nodePeakCeilingBytes", {})
        for role, bound in predicted.items():
            node = f"{target.name}-{role}"
            memory = self.bootstrap.lifecycle.profiles.load_profile(name=target.profile)["nodes"][
                role
            ]["memoryBytes"]
            non_pod = memory - bound["schedulerEnvelope"]["memoryBytes"]
            ceiling = non_pod + bound["activeMemoryLimitBytes"]
            maxima[node] = max(maxima.get(node, 0), ceiling)
            if any(
                metrics[node][key] != previous[node][key]
                for key in ("startedAt", "cgroupIdentity", "id")
            ):
                raise ValueError("Node lifetime changed during Cilium qualification")
            if metrics[node]["memoryPeakBytes"] > maxima[node]:
                raise ValueError(
                    f"Measured {role} lifetime peak exceeds the accounted Cilium stage ceiling"
                )

    def check_failure_events(self, target: Target) -> None:
        """Reject kernel and scheduling failures even after readiness recovers."""
        failures = {"Evicted", "BackOff", "OOMKilling", "Preempted", "UnexpectedAdmissionError"}
        if any(event.get("reason") in failures for event in self.list_resources(target, "events")):
            raise ValueError(
                "Eviction, runtime failure or unexpected Pod restart occurred during qualification"
            )
