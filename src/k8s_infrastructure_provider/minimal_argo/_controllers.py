"""Observe Kubernetes state and issue identity-bound controller operations."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Protocol

from .. import contains, reference  # noqa: TID252  Use the selected archive.
from ..delegated_argo import Delegation  # noqa: TID252  Use the selected archive.
from ..delegated_argo import compat as delegated  # noqa: TID252  Use the selected archive.
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..network import resources as pod_resources  # noqa: TID252  Use the selected archive.
from . import _inventory
from ._pods import checked_pod, controller_owner, observation, spec_digest
from ._receipts import (
    GOVERNING_KINDS,
    INSTALLATION,
    check_installed_document,
    governing_digest,
)

type Document = dict[str, Any]


digest = admission.digest
labels = delegated.labels

pod_bounds = pod_resources.pod_bounds
ROLE = pod_resources.ROLE
SYSTEM = pod_resources.SYSTEM
EXTRA_MEMORY = pod_resources.EXTRA_MEMORY


class Runtime(Protocol):
    def remaining_timeout(self) -> int: ...
    def read_readiness(self, target: Target) -> list[Document]: ...
    def node_identity(self, target: Target) -> dict[str, Document]: ...
    def verify_nodes(self, nodes: dict[str, Document], *, profile: str) -> None: ...


class Authority(Protocol):
    def namespaces_delegated(self, target: Target, delegation: Delegation) -> dict[str, str]: ...
    def read_resources(
        self, target: Target, documents: list[Document]
    ) -> dict[tuple[str, str, str | None], Document]: ...
    def verify_admission(self, target: Target, documents: list[Document]) -> None: ...
    def inventory(
        self, target: Target, shared: list[Document], documents: list[Document], *, complete: bool
    ) -> dict[tuple[str, str, str | None], Document]: ...


class Admission(Protocol):
    def read_fence(self, target: Target, delegation: Delegation) -> Document: ...
    def set_closed(
        self,
        target: Target,
        delegation: Delegation,
        *,
        closed: bool,
        expected_uid: str | None = None,
        freeze_gitops: bool = False,
    ) -> None: ...


@dataclass(frozen=True)
class Controllers:
    """Keep Kubernetes reads and writes inside the supplied deadline."""

    kube: Callable[..., str]
    runtime: Runtime
    authority: Authority
    fence: Admission
    sleep: Callable[[float], None]

    def resources(self, target: Target, namespace: str, name: str) -> list[Document]:
        raw = self.kube(target, ["-n", namespace, "get", name, "-o", "json"])
        result = json.loads(raw)
        if result.get("kind") != "List" or not isinstance(result.get("items"), list):
            raise ValueError("Expected an exact Kubernetes list")
        items: list[Document] = result["items"]
        return items

    def controller_workloads(self, target: Target, delegation: Delegation) -> dict[str, Document]:
        workloads = [
            item
            for namespace in (delegation.gitops, delegation.controllers)
            for item in self.resources(target, namespace, "deployments,statefulsets")
        ]
        found = {item["metadata"]["name"]: item for item in workloads}
        if len(found) != len(workloads):
            raise ValueError("Argo controller inventory is ambiguous")
        return found

    def inventory(
        self, target: Target, delegation: Delegation, receipt: Document
    ) -> dict[str, Document]:
        """Reject changes to the recorded controllers, UIDs or specifications."""
        found = self.controller_workloads(target, delegation)
        records = receipt["controllers"]
        exact = _inventory.controller_names(delegation)
        if set(found) != set(records) or set(records) != set(exact):
            raise ValueError("Argo controller inventory changed")
        for name, expected in records.items():
            item = found[name]
            metadata = item["metadata"]
            if (
                (item["kind"], metadata["namespace"]) != exact[name]
                or metadata.get("annotations", {}).get(INSTALLATION) != receipt["installation"]
                or not contains(labels(delegation), metadata.get("labels"))
                or item["kind"] != expected["kind"]
                or metadata["namespace"] != expected["namespace"]
                or metadata["uid"] != expected["uid"]
                or spec_digest(item) != expected["specDigest"]
                or metadata.get("deletionTimestamp")
                or type(item["spec"]["replicas"]) is not int
                or item["spec"]["replicas"] not in (0, 1)
            ):
                raise ValueError("Argo controller identity, specification or replica range changed")
        return found

    def controller_pods(
        self, target: Target, delegation: Delegation, workloads: dict[str, Document]
    ) -> dict[str, list[Document]]:
        deployment_ids = {
            item["metadata"]["uid"]: name
            for name, item in workloads.items()
            if item["kind"] == "Deployment"
        }
        owners = {
            ("StatefulSet", item["metadata"]["uid"]): name
            for name, item in workloads.items()
            if item["kind"] == "StatefulSet"
        }
        pods: dict[str, list[Document]] = {name: [] for name in workloads}
        for namespace in (delegation.gitops, delegation.controllers):
            for replica_set in self.resources(target, namespace, "replicasets"):
                owner = controller_owner(replica_set)
                if owner.get("kind") == "Deployment" and owner.get("uid") in deployment_ids:
                    owners["ReplicaSet", replica_set["metadata"]["uid"]] = deployment_ids[
                        owner["uid"]
                    ]
            for pod in self.resources(target, namespace, "pods"):
                owner = controller_owner(pod)
                name = owners.get((owner.get("kind", ""), owner.get("uid", "")))
                if not name or workloads[name]["metadata"]["namespace"] != namespace:
                    raise ValueError("Unexpected Pod ownership in Argo controller namespaces")
                pods[name].append(pod)
        return pods

    def admit_pod(self, target: Target, workload: Document) -> Document:
        metadata, template = workload["metadata"], workload["spec"]["template"]
        controller = (
            "statefulset-controller"
            if workload["kind"] == "StatefulSet"
            else "replicaset-controller"
        )
        name = metadata["name"] + "-lifecycle-admission"
        pod = {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {
                **deepcopy(template.get("metadata", {})),
                "name": name,
                "namespace": metadata["namespace"],
            },
            "spec": template["spec"],
        }
        if workload["kind"] == "StatefulSet":
            pod["metadata"]["ownerReferences"] = [
                {
                    "kind": "StatefulSet",
                    "apiVersion": "apps/v1",
                    "name": metadata["name"],
                    "uid": metadata["uid"],
                    "controller": True,
                }
            ]
        raw = self.kube(
            target,
            [
                f"--as=system:serviceaccount:kube-system:{controller}",
                "--as-group=system:authenticated",
                "--as-group=system:serviceaccounts",
                "--as-group=system:serviceaccounts:kube-system",
                "create",
                "--dry-run=server",
                "-f",
                "-",
                "-o",
                "json",
            ],
            [pod],
        )
        value = json.loads(raw)
        items = value["items"] if value.get("kind") == "List" else [value]
        if (
            len(items) != 1
            or reference(items[0]) != reference(pod)
            or items[0]["spec"].get("nodeName")
        ):
            raise ValueError("Argo Pod admission returned an unexpected resource or placement")
        return checked_pod(template["spec"], items[0]["spec"])

    def terminal_workflows(self, target: Target, delegation: Delegation) -> None:
        if any(
            item.get("status", {}).get("phase") not in {"Succeeded", "Failed", "Error"}
            for item in self.resources(target, delegation.managed, "workflows.argoproj.io")
        ):
            raise ValueError("Nonterminal Workflows remain in the delegated release namespace")

    def scale(self, target: Target, workload: Document, replicas: int) -> None:
        """Test live identity and replica intent in the same JSON Patch."""
        current = workload["spec"]["replicas"]
        if current == replicas:
            return
        metadata = workload["metadata"]
        checks = [
            ("metadata/uid", metadata["uid"]),
            ("metadata/resourceVersion", metadata["resourceVersion"]),
            ("spec/replicas", current),
        ]
        patch = [
            {"op": "test", "path": "/" + key, "value": expected} for key, expected in checks
        ] + [{"op": "replace", "path": "/spec/replicas", "value": replicas}]
        self.kube(
            target,
            [
                "-n",
                metadata["namespace"],
                "patch",
                f"{workload['kind'].lower()}/{metadata['name']}",
                "--type=json",
                "--field-manager=k8s-infrastructure-minimal-argo-lifecycle",
                "-p",
                json.dumps(patch),
            ],
        )

    def wait(
        self, target: Target, delegation: Delegation, receipt: Document, desired: Document
    ) -> Document:
        while True:
            self.runtime.remaining_timeout()
            live = self.inventory(target, delegation, receipt)
            pods = self.controller_pods(target, delegation, live)
            result = observation(target, live, pods)
            if any(result[name]["replicas"] != replicas for name, replicas in desired.items()):
                raise ValueError("Argo replica intent changed during observation")
            if all(result[name]["observed"] for name in desired):
                return result
            self.sleep(min(2, self.runtime.remaining_timeout()))

    def reviewed_applications(self, target: Target, delegation: Delegation) -> str:
        # ApplicationSets can rewrite generated Application intent at controller start.
        if self.resources(target, delegation.gitops, "applicationsets.argoproj.io"):
            raise ValueError("ApplicationSet reconciliation requires a separately reviewed phase")
        reviewed = {}
        for item in self.resources(target, delegation.gitops, "applications.argoproj.io"):
            automated = item.get("spec", {}).get("syncPolicy", {}).get("automated")
            if automated is not None and automated.get("enabled") is not False:
                raise ValueError(
                    "Application automated sync must be disabled before restoring Argo"
                )
            operation = item.get("status", {}).get("operationState")
            if (
                item["metadata"].get("deletionTimestamp")
                or item.get("operation") is not None
                or operation is not None
                and operation.get("phase") not in {"Succeeded", "Failed", "Error"}
            ):
                raise ValueError("Application operation or deletion remains in progress")
            uid = item["metadata"].get("uid")
            if not uid or uid in reviewed:
                raise ValueError("Application inventory lacks unique identities")
            reviewed[uid] = item["spec"]
        return digest(reviewed)

    def live_worker_pods(self, target: Target) -> list[Document]:
        raw = self.kube(target, ["get", "pods", "--all-namespaces", "-o", "json"])
        collection = json.loads(raw)
        if collection.get("kind") != "List" or not isinstance(collection.get("items"), list):
            raise ValueError("Expected an exact Kubernetes Pod list")
        worker = f"{target.name}-worker"
        pods = []
        for item in collection["items"]:
            spec = item["spec"]
            if item["status"].get("phase") in {"Succeeded", "Failed"} and not item["metadata"].get(
                "deletionTimestamp"
            ):
                continue
            node = spec.get("nodeName")
            if node == worker:
                pods.append(item)
            elif node is None and spec.get("nodeSelector", {}).get(ROLE) != "control-plane":
                raise ValueError("Unassigned Pod can change the worker envelope; inspect placement")
        return pods

    def check_worker_fit(self, target: Target, pending: Document | None = None) -> None:
        """Charge the pending startup alongside resident and system Pods."""
        readiness = self.runtime.read_readiness(target)
        capacity = next(item["schedulerEnvelope"] for item in readiness if item["role"] == "worker")
        cpu = memory_requests = memory_limits = extra = system_cpu = system_memory = 0
        for pod in self.live_worker_pods(target):
            if pod["spec"].get("ephemeralContainers"):
                raise ValueError("Ephemeral containers are outside the finite worker envelope")
            counts = pod_bounds(pod["spec"])
            requested_cpu = counts["effectiveRequests"]["cpu"]
            steady = counts["steadyLimits"]["memory"]
            startup = counts["effectiveLimits"]["memory"]
            starting = _starting(pod)
            cpu += requested_cpu
            memory_requests += counts["effectiveRequests"]["memory"]
            memory_limits += startup if starting else steady
            if starting:
                extra += startup - steady
            if _reserved_system_pod(pod["metadata"]):
                system_cpu += requested_cpu
                system_memory += startup if starting else steady
        cpu += max(0, SYSTEM["worker"]["cpu"] - system_cpu)
        memory_requests += max(0, SYSTEM["worker"]["memory"] - system_memory)
        memory_limits += max(0, SYSTEM["worker"]["memory"] - system_memory)
        if pending:
            counts = pod_bounds(pending)
            cpu += counts["effectiveRequests"]["cpu"]
            memory_requests += counts["effectiveRequests"]["memory"]
            memory_limits += counts["effectiveLimits"]["memory"]
            extra += counts["effectiveLimits"]["memory"] - counts["steadyLimits"]["memory"]
        if (
            extra > EXTRA_MEMORY
            or cpu > capacity["cpuMillicores"]
            or max(memory_requests, memory_limits) > capacity["memoryBytes"]
        ):
            raise ValueError("Argo startup or resident Pods exceed the reviewed worker envelope")

    def create_missing(
        self,
        target: Target,
        documents: list[Document],
        found: dict[tuple[str, str, str | None], Document],
    ) -> None:
        missing = [item for item in documents if reference(item) not in found]
        if missing:
            # Create refuses an object that appeared since preflight. Apply could
            # otherwise change that object's fields before our next ownership read.
            self.kube(target, ["create", "-f", "-"], missing)

    def refuse_legacy_grants(self, target: Target, delegation: Delegation) -> None:
        for namespace in delegation.workload_namespaces:
            if any(
                item["metadata"]["name"] == "delegated-argocd"
                for item in self.resources(target, namespace, "roles,rolebindings")
            ):
                raise ValueError(
                    "Remove the reviewed legacy delegated-argocd grant before proceeding"
                )

    def governing_anchors(self, target: Target, support: list[Document]) -> list[Document]:
        documents = [item for item in support if item["kind"] in GOVERNING_KINDS]
        found = self.authority.read_resources(target, documents)
        anchors = []
        for item in documents:
            actual = found.get(reference(item))
            if actual is None or not actual["metadata"].get("uid"):
                raise ValueError("Reviewed Argo governing support is missing")
            check_installed_document(item, actual)
            anchors.append(
                {
                    "resource": {
                        "apiVersion": item["apiVersion"],
                        "kind": item["kind"],
                        "metadata": {
                            key: value
                            for key, value in item["metadata"].items()
                            if key in {"name", "namespace"}
                        },
                    },
                    "uid": actual["metadata"]["uid"],
                    "digest": governing_digest(actual),
                }
            )
        return anchors

    def verify_governing_support(
        self, target: Target, delegation: Delegation, receipt: Document
    ) -> None:
        self.refuse_legacy_grants(target, delegation)
        namespaces = self.authority.namespaces_delegated(target, delegation)
        if receipt["consumerNamespaces"] != namespaces:
            raise ValueError("Consumer namespace UIDs differ from Argo lifecycle receipt")
        anchors = receipt["governingSupport"]
        documents = [anchor["resource"] for anchor in anchors]
        if any(item["kind"] not in GOVERNING_KINDS for item in documents):
            raise ValueError("Invalid Argo governing support receipt")
        found = self.authority.read_resources(target, documents)
        for anchor in anchors:
            actual = found.get(reference(anchor["resource"]))
            if (
                actual is None
                or actual["metadata"].get("uid") != anchor["uid"]
                or actual["metadata"].get("deletionTimestamp")
                or governing_digest(actual) != anchor["digest"]
            ):
                raise ValueError("Argo governing support drifted from the lifecycle receipt")
        if self.fence.read_fence(target, delegation)["metadata"]["uid"] != receipt["fenceUID"]:
            raise ValueError("Recorded Argo lifecycle fence is missing or has a different UID")
        self.authority.verify_admission(target, documents)


def _starting(pod: Document) -> bool:
    return pod["status"].get("phase") != "Running" or any(
        condition["type"] == "Initialized" and condition["status"] != "True"
        for condition in pod["status"].get("conditions", [])
    )


def _reserved_system_pod(metadata: Document) -> bool:
    return metadata["namespace"] in {"kube-system", "local-path-storage"} and metadata.get(
        "labels", {}
    ).get("k8s-app") not in {"cilium", "cilium-envoy"}
