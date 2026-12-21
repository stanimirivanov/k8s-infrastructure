"""Check exact workload, Pod and initializer identities after admission."""

from __future__ import annotations

from typing import Any

from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..minimal_network import compat as network  # noqa: TID252  Use the selected archive.
from ..network import resources  # noqa: TID252  Use the selected archive.
from ..resource_peaks import compat as peaks  # noqa: TID252  Use the selected archive.

type Document = dict[str, Any]

digest = admission.digest
normalized = resources.normalized
pod_bounds = resources.pod_bounds
verify_pod_authority = network.verify_pod_authority
peak_observation = peaks.inventory


def controller_owner(item: Document) -> Document:
    return next(
        (
            ref
            for ref in item["metadata"].get("ownerReferences", [])
            if ref.get("controller") is True
        ),
        {},
    )


def spec_digest(workload: Document) -> str:
    return digest({key: field for key, field in workload["spec"].items() if key != "replicas"})


def observation(
    target: Target, workloads: dict[str, Document], pods: dict[str, list[Document]]
) -> Document:
    return {
        name: {
            "replicas": item["spec"]["replicas"],
            "observed": converged(target, item, pods[name]),
            "pods": [pod["metadata"]["uid"] for pod in pods[name]],
        }
        for name, item in workloads.items()
    }


def pod_ready(target: Target, workload: Document, pod: Document) -> bool:
    spec, status = pod["spec"], pod["status"]
    want = workload["spec"]["template"]["spec"]
    if (
        pod["metadata"].get("deletionTimestamp")
        or status.get("phase") != "Running"
        or not any(
            entry.get("type") == "Ready" and entry.get("status") == "True"
            for entry in status.get("conditions", [])
        )
    ):
        return False
    if spec.get("nodeName") != f"{target.name}-worker":
        raise ValueError("Observed Argo Pod is outside its exact worker placement")
    checked_pod(want, spec)
    return _containers_ready(want, status)


def _containers_ready(want: Document, status: Document) -> bool:
    for stage, field in (
        ("containers", "containerStatuses"),
        ("initContainers", "initContainerStatuses"),
    ):
        observed = {container["name"]: container for container in status.get(field, [])}
        if set(observed) != {container["name"] for container in want.get(stage, [])}:
            return False
        for wanted in want.get(stage, []):
            container = observed[wanted["name"]]
            if not _container_ready(stage, wanted, container):
                return False
    return True


def restored_initializers(
    target: Target, pods: dict[str, list[Document]], restored: Document
) -> list[Document]:
    initializers = []
    for name, items in pods.items():
        if [pod["metadata"]["uid"] for pod in items] != restored[name]:
            raise ValueError("Argo Pods changed while recording installed initializers")
        for pod in items:
            statuses = {
                item["name"]: item for item in pod["status"].get("initContainerStatuses", [])
            }
            for init in pod["spec"].get("initContainers", []):
                status = statuses[init["name"]]
                terminated = status.get("state", {}).get("terminated", {})
                attempt = peak_observation.attempt(
                    {"terminated": terminated}, status.get("containerID")
                )
                if (
                    pod["spec"].get("nodeName") != f"{target.name}-worker"
                    or init.get("restartPolicy") == "Always"
                    or status.get("restartCount") != 0
                    or terminated.get("exitCode") != 0
                    or attempt["startedAtNs"] is None
                    or attempt["finishedAtNs"] is None
                ):
                    raise ValueError(
                        "Restored Argo initializer has no successful installed lifecycle"
                    )
                initializers.append(
                    {
                        "controller": name,
                        "namespace": pod["metadata"]["namespace"],
                        "node": pod["spec"]["nodeName"],
                        "podUid": pod["metadata"]["uid"],
                        "containerName": init["name"],
                        "image": init["image"],
                        "resources": init["resources"],
                        "exitCode": terminated["exitCode"],
                        **attempt,
                    }
                )
    return sorted(initializers, key=lambda row: (row["controller"], row["containerName"]))


def checked_pod(template: Document, admitted: Document) -> Document:
    if (
        admitted.get("nodeSelector") != template["nodeSelector"]
        or admitted.get("ephemeralContainers")
        or normalized(pod_bounds(admitted)) != normalized(pod_bounds(template))
        or any(
            [(c["name"], c.get("image"), c.get("imagePullPolicy")) for c in admitted.get(stage, [])]
            != [
                (c["name"], c.get("image"), c.get("imagePullPolicy"))
                for c in template.get(stage, [])
            ]
            for stage in ("containers", "initContainers")
        )
        or any(
            admitted.get(field) != template.get(field)
            for field in (
                "affinity",
                "schedulerName",
                "priorityClassName",
                "schedulingGates",
                "resourceClaims",
            )
        )
    ):
        raise ValueError("Admitted Argo Pod differs from finite worker startup selection")
    # Argo's reviewed ServiceAccounts use normal mount defaulting except for
    # the repo-server Pod. Validate the same standard projection as Cilium.
    verify_pod_authority(
        {"automountServiceAccountToken": True, **template},
        {"automountServiceAccountToken": True, **admitted},
    )
    return admitted


def converged(target: Target, workload: Document, pods: list[Document]) -> bool:
    replicas = workload["spec"]["replicas"]
    status = workload.get("status", {})
    return (
        status.get("observedGeneration") == workload["metadata"]["generation"]
        and status.get("replicas", 0) == replicas
        and status.get("readyReplicas", 0) == replicas
        and len(pods) == replicas
        and (not pods or pod_ready(target, workload, pods[0]))
    )


def _container_ready(stage: str, wanted: Document, container: Document) -> bool:
    if container.get("restartCount") != 0:
        raise ValueError("Argo startup restarted a container; inspect installed evidence")
    if stage == "containers" or wanted.get("restartPolicy") == "Always":
        if not container.get("ready") or "running" not in container.get("state", {}):
            return False
    elif container.get("state", {}).get("terminated", {}).get("exitCode") != 0:
        return False
    return True
