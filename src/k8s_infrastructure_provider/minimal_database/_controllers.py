"""Admit rendered database Pods and scale only the observed Deployment."""

import json
import time
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .. import contains, reference  # noqa: TID252  Use the selected archive.
from ..database import compat as db  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ..minimal_network import compat as network  # noqa: TID252  Use the selected archive.
from ..network import compat as cni  # noqa: TID252  Use the selected archive.
from ..network import resources as pod_resources  # noqa: TID252  Use the selected archive.

type Document = dict[str, Any]


def pod_spec(manifest: Document) -> Document:
    """Read the rendered controller template."""
    spec: Document = manifest["spec"]["template"]["spec"]
    return spec


def check_pod(manifest: Document, pod: Document) -> Document:
    """Verify all API-admitted containers before using their bounds."""
    template = pod_spec(manifest)
    actual = pod["spec"]
    layout = ("containers", "initContainers")
    bounds = pod_resources.pod_bounds(actual)
    if (
        actual.get("ephemeralContainers")
        or actual.get("nodeSelector") != template["nodeSelector"]
        or any(
            [(c["name"], c["image"], c.get("imagePullPolicy")) for c in actual.get(group, [])]
            != [(c["name"], c["image"], c.get("imagePullPolicy")) for c in template.get(group, [])]
            for group in layout
        )
        or pod_resources.normalized(bounds)
        != pod_resources.normalized(pod_resources.pod_bounds(template))
    ):
        raise ValueError(
            "Admitted database Pod differs from finite placement, image or resource inventory"
        )
    network.verify_pod_authority(template, actual)
    return bounds


def deployment_evidence(
    target: Target,
    manifest: Document,
    actual: Document | None,
    inventory: tuple[list[Document], list[Document]],
    staged: Document,
) -> tuple[str, Document]:
    """Bind the single worker Pod to its Deployment through a ReplicaSet."""
    name = manifest["metadata"]["name"]
    if actual is None or not contains(
        cni.comparable_spec(manifest, minimal=True), cni.comparable_spec(actual, minimal=True)
    ):
        raise ValueError("Admitted database Deployment drifted from its rendered specification")
    cni.verify_pod_template(manifest, actual)
    replicas, pods = inventory
    deployment_uid = actual["metadata"]["uid"]
    owners = {
        item["metadata"]["uid"] for item in replicas if network.owner_uid(item) == deployment_uid
    }
    pods = [pod for pod in pods if network.owner_uid(pod) in owners]
    worker = f"{target.name}-worker"
    if (
        len(pods) != 1
        or pods[0]["spec"].get("nodeName") != worker
        or pods[0]["metadata"].get("deletionTimestamp")
    ):
        raise ValueError(f"Database Deployment {name} has unexpected placement or Pod overlap")
    pod = pods[0]
    bounds = check_pod(manifest, pod)
    return deployment_uid, {
        "uid": pod["metadata"]["uid"],
        "node": worker,
        "bounds": bounds,
        "containerEvidence": network.completed_containers(pod, bounds, staged[worker]),
    }


@dataclass
class Controllers:
    """Bind native create, rollout and guarded restart to one kubectl adapter."""

    kube: Callable[..., str]
    remaining_timeout: Callable[..., int]

    def admit_pod(self, target: Target, manifest: Document) -> Document:
        """Check the server dry-run result before creating a Deployment."""
        template = manifest["spec"]["template"]
        namespace, name = manifest["metadata"]["namespace"], manifest["metadata"]["name"]
        pod = {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {
                **deepcopy(template.get("metadata", {})),
                "name": name + "-qualification-admission",
                "namespace": namespace,
            },
            "spec": pod_spec(manifest),
        }
        result = json.loads(
            self.kube(target, ["create", "--dry-run=server", "-f", "-", "-o", "json"], [pod])
        )
        items = result["items"] if result.get("kind") == "List" else [result]
        if len(items) != 1 or reference(items[0]) != reference(pod):
            raise ValueError("Database Pod admission returned an unexpected resource")
        return check_pod(manifest, items[0])

    def wait_deployment(self, target: Target, manifest: Document) -> None:
        """Wait for the selected Deployment under the shared deadline."""
        metadata = manifest["metadata"]
        self.kube(
            target,
            [
                "-n",
                metadata["namespace"],
                "rollout",
                "status",
                "deployment/" + metadata["name"],
                "--timeout=120s",
            ],
            request_timeout=120,
        )

    def create_objects(self, target: Target, documents: list[Document]) -> None:
        """Use create so competing ownership fails closed."""
        # Atomic create refuses names claimed after inventory.
        for item in documents:
            self.kube(
                target,
                ["create", f"--field-manager={db.MANAGER}", "-f", "-"],
                [item],
                request_timeout=120,
            )

    def install_support(self, target: Target, group: list[Document]) -> None:
        """Establish schemas before creating namespaces and support objects."""
        schemas = [item for item in group if item["kind"] == "CustomResourceDefinition"]
        for item in schemas:
            self.create_objects(target, [item])
            self.kube(
                target,
                [
                    "wait",
                    "--for=condition=Established",
                    "crd/" + item["metadata"]["name"],
                    "--timeout=90s",
                ],
                request_timeout=90,
            )
        self.create_objects(target, [item for item in group if item["kind"] == "Namespace"])
        self.create_objects(
            target,
            [
                item
                for item in group
                if item["kind"] in db.BUILTINS
                and item["kind"] not in {"Namespace", "CustomResourceDefinition", "Deployment"}
            ],
        )

    def restart_controller(
        self,
        target: Target,
        manifest: Document,
        deployment_uid: str,
        pod_uid: str,
        after_drain: Callable[[], None],
    ) -> None:
        """Stop one exact Deployment before resuming the same object."""
        name, namespace = manifest["metadata"]["name"], manifest["metadata"]["namespace"]
        prefix = ["-n", namespace]

        def scale(previous: int, requested: int) -> None:
            actual = json.loads(
                self.kube(target, [*prefix, "get", "deployment", name, "-o", "json"])
            )
            if (
                actual["metadata"].get("deletionTimestamp")
                or actual["metadata"]["uid"] != deployment_uid
            ):
                raise ValueError("Database Deployment identity changed before scaling")
            changes = [
                {"op": "test", "path": "/metadata/uid", "value": deployment_uid},
                {
                    "op": "test",
                    "path": "/metadata/resourceVersion",
                    "value": actual["metadata"]["resourceVersion"],
                },
                {"op": "test", "path": "/spec/replicas", "value": previous},
                {"op": "replace", "path": "/spec/replicas", "value": requested},
            ]
            self.kube(
                target,
                [
                    *prefix,
                    "patch",
                    "deployment",
                    name,
                    "--type=json",
                    "--patch",
                    json.dumps(changes),
                ],
            )

        scale(1, 0)
        with isolated.deadline(90):
            while True:
                self.remaining_timeout()
                replicas = [
                    item
                    for item in json.loads(
                        self.kube(target, [*prefix, "get", "replicasets", "-o", "json"])
                    )["items"]
                    if network.owner_uid(item) == deployment_uid
                ]
                owners = {item["metadata"]["uid"] for item in replicas}
                pods = json.loads(self.kube(target, [*prefix, "get", "pods", "-o", "json"]))[
                    "items"
                ]
                if not any(item["spec"]["replicas"] for item in replicas) and not any(
                    pod["metadata"]["uid"] == pod_uid or network.owner_uid(pod) in owners
                    for pod in pods
                ):
                    break
                time.sleep(1)
        after_drain()
        scale(0, 1)


__all__ = ["pod_spec", "check_pod", "deployment_evidence", "Controllers"]
