"""Native fixture creation and identity-checked Kubernetes observations."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

type Document = dict[str, Any]


def marker_statement(marker: str) -> str:
    """Restrict the SQL marker to a provider-generated UUID or Kubernetes UID."""
    if not re.fullmatch(r"[a-f0-9-]{36}", marker):
        raise ValueError("Neutral PostgreSQL fixture has an invalid UID")
    return (
        "CREATE TABLE neutral_persistence(marker text PRIMARY KEY); "  # noqa: S608  Validated UID alphabet excludes SQL delimiters.
        f"INSERT INTO neutral_persistence VALUES ('{marker}');"
    )


class Target(Protocol):
    """Public target identity needed to select the neutral namespace and worker."""

    @property
    def name(self) -> str: ...
    @property
    def consumer(self) -> str: ...


LABEL = "k8s-infrastructure.io/consumer"
POD_UID_ENV = {"name": "FIXTURE_POD_UID", "valueFrom": {"fieldRef": {"fieldPath": "metadata.uid"}}}


@dataclass(frozen=True)
class Probes[T: Target]:
    """Use a bound kubectl adapter and immutable fixture images."""

    kube: Callable[..., str]
    create_identified: Callable[[T, Document], Document]
    postgres_image: Callable[[], str]
    probe_image: Callable[[], str]
    storage_class: str

    def pvc(self, namespace: str, name: str, **spec: Any) -> Document:
        """Request a single local retained claim for a disposable fixture."""
        return {
            "apiVersion": "v1",
            "kind": "PersistentVolumeClaim",
            "metadata": {"name": name, "namespace": namespace},
            "spec": {
                "storageClassName": self.storage_class,
                "accessModes": ["ReadWriteOnce"],
                "resources": {"requests": {"storage": "1Gi"}},
                **spec,
            },
        }

    def probe_pod(
        self,
        target: T,
        namespace: str,
        claim: str,
        *,
        node_selector: dict[str, str] | None = None,
        image: str | None = None,
    ) -> Document:
        """Mount one claim on the selected worker without a service account token."""
        return {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": "retention-probe", "namespace": namespace},
            "spec": {
                "automountServiceAccountToken": False,
                "restartPolicy": "Never",
                "nodeSelector": {
                    LABEL: target.consumer,
                    "k8s-infrastructure.io/role": "worker",
                    **(node_selector or {}),
                },
                "securityContext": {
                    "runAsNonRoot": True,
                    "runAsUser": 10001,
                    "fsGroup": 10001,
                    "seccompProfile": {"type": "RuntimeDefault"},
                },
                "containers": [
                    {
                        "name": "probe",
                        "image": image if image is not None else self.probe_image(),
                        "command": ["sh", "-c", "sleep 3600"],
                        "resources": {
                            "requests": {"cpu": "10m", "memory": "32Mi"},
                            "limits": {"cpu": "200m", "memory": "64Mi"},
                        },
                        "securityContext": {
                            "allowPrivilegeEscalation": False,
                            "readOnlyRootFilesystem": True,
                            "capabilities": {"drop": ["ALL"]},
                        },
                        "volumeMounts": [{"name": "data", "mountPath": "/data"}],
                    }
                ],
                "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": claim}}],
            },
        }

    def cluster(self, target: T, namespace: str) -> Document:
        """Declare a disposable single-instance PostgreSQL cluster."""
        return {
            "apiVersion": "postgresql.cnpg.io/v1",
            "kind": "Cluster",
            "metadata": {
                "name": "neutral-postgres",
                "namespace": namespace,
                "annotations": {"argocd.argoproj.io/sync-options": "Prune=false,Delete=false"},
            },
            "spec": {
                "instances": 1,
                "imageName": self.postgres_image(),
                "storage": {"size": "1Gi", "storageClass": self.storage_class},
                "affinity": {
                    "nodeSelector": {LABEL: target.consumer, "k8s-infrastructure.io/role": "worker"}
                },
                "resources": {
                    "requests": {"cpu": "100m", "memory": "256Mi"},
                    "limits": {"cpu": "500m", "memory": "768Mi"},
                },
            },
        }

    def uid_delete(self, target: T, item: Document) -> None:
        """Delete only the resource UID captured during inspection."""
        plurals = {
            "Pod": "pods",
            "Deployment": "deployments",
            "ConfigMap": "configmaps",
            "Gateway": "gateways",
            "Namespace": "namespaces",
        }
        metadata = item["metadata"]
        uid = metadata.get("uid")
        if not isinstance(uid, str) or not uid:
            raise ValueError("Neutral deletion requires a resource UID")
        prefix = "/api/v1" if item["apiVersion"] == "v1" else "/apis/" + item["apiVersion"]
        scope = "/namespaces/" + metadata["namespace"] if "namespace" in metadata else ""
        path = f"{prefix}{scope}/{plurals[item['kind']]}/{metadata['name']}"
        self.kube(
            target,
            [
                "delete",
                "--raw",
                path,
                "-f",
                "-",
            ],
            input_data=json.dumps(
                {
                    "apiVersion": "v1",
                    "kind": "DeleteOptions",
                    "preconditions": {"uid": uid},
                    "propagationPolicy": "Foreground",
                }
            ).encode(),
        )

    def get(self, target: T, namespace: str, kind: str, name: str) -> Document:
        """Return the observed resource or an empty mapping when absent."""
        raw = self.kube(
            target, ["-n", namespace, "get", kind, name, "--ignore-not-found", "-o", "json"]
        )
        result: Document = json.loads(raw) if raw.strip() else {}
        return result

    def get_identified(self, target: T, namespace: str, kind: str, item: Document) -> Document:
        """Require the object observed at this name to have the expected UID."""
        expected = item["metadata"]
        actual = self.get(target, namespace, kind, expected["name"])
        metadata = actual.get("metadata", {})
        if metadata.get("uid") != expected["uid"] or metadata.get("deletionTimestamp"):
            raise ValueError(f"Neutral {kind} fixture identity differs")
        return actual

    def primary(
        self,
        target: T,
        namespace: str,
        *,
        different_uid: str | None = None,
        created_cluster: Document | None = None,
    ) -> str:
        """Wait for a ready primary and optionally require a replacement Pod."""
        deadline = time.monotonic() + 300
        while True:
            kind = "clusters.postgresql.cnpg.io"
            actual = (
                self.get(target, namespace, kind, "neutral-postgres")
                if created_cluster is None
                else self.get_identified(target, namespace, kind, created_cluster)
            )
            status = actual.get("status", {})
            name = status.get("currentPrimary")
            if isinstance(name, str) and name and status.get("readyInstances") == 1:
                pod = self.get(target, namespace, "pod", name)
                if (
                    pod
                    and pod["metadata"]["uid"] != different_uid
                    and any(
                        c["type"] == "Ready" and c["status"] == "True"
                        for c in pod.get("status", {}).get("conditions", [])
                    )
                ):
                    return name
            if time.monotonic() >= deadline:
                raise ValueError("Neutral PostgreSQL did not reach native readiness")
            time.sleep(2)

    def sql(
        self, target: T, namespace: str, pod: str, statement: str, *, pod_uid: str | None = None
    ) -> str:
        """Run psql against the selected primary and propagate SQL errors."""
        guard = (
            []
            if pod_uid is None
            else [
                "sh",
                "-ec",
                'test "$FIXTURE_POD_UID" = "$1"; shift; exec "$@"',
                "--",
                pod_uid,
            ]
        )
        return self.kube(
            target,
            [
                "-n",
                namespace,
                "exec",
                pod,
                "-c",
                "postgres",
                "--",
                *guard,
                "psql",
                "-X",
                "-A",
                "-t",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "postgres",
                "-d",
                "postgres",
                "-c",
                statement,
            ],
        ).strip()

    def admission(self, target: T, namespace: str) -> None:
        """Check accepted and denied dry runs before provisioning storage."""
        valid = self.pvc(namespace, "admission-probe")
        args = ["create", "--dry-run=server", "-f", "-", "-o", "name"]
        for size in ("1Gi", "2Gi", "3Gi", "4Gi"):
            accepted = self.pvc(
                namespace, "admission-probe", resources={"requests": {"storage": size}}
            )
            self.kube(target, args, [accepted])
        for spec in (
            {"storageClassName": "standard"},
            {"accessModes": ["ReadWriteMany"]},
            {"resources": {"requests": {"storage": "5Gi"}}},
            {"resources": {"requests": {"storage": "512Mi"}}},
            {"resources": {"requests": {"storage": "1536Mi"}}},
        ):
            invalid = self.pvc(namespace, "admission-probe", **spec)
            try:
                self.kube(target, args, [invalid])
            except ValueError:
                self.kube(target, args, [valid])  # A broken API cannot count as rejection.
            else:
                raise ValueError("Unsafe storage request was admitted")
        store = {
            "apiVersion": "barmancloud.cnpg.io/v1",
            "kind": "ObjectStore",
            "metadata": {"name": "neutral-api-probe", "namespace": namespace},
            "spec": {"configuration": {"destinationPath": "s3://neutral-not-created/"}},
        }
        self.kube(
            target, args, [store]
        )  # API-only: never create a bucket or test credentials implicitly.

    def bound_volume(self, target: T, claim: Document, *, node: str) -> Document:
        """Verify a bound retained volume and its exact live claim and node affinity."""
        metadata = claim["metadata"]
        spec = claim["spec"]
        if (
            claim["status"]["phase"] != "Bound"
            or spec["storageClassName"] != self.storage_class
            or spec["accessModes"] != ["ReadWriteOnce"]
        ):
            raise ValueError("Neutral claim did not bind using the retained class")
        volume: Document = json.loads(
            self.kube(target, ["get", "pv", spec["volumeName"], "-o", "json"])
        )
        volume_spec = volume["spec"]
        reference = volume_spec["claimRef"]
        terms = volume_spec["nodeAffinity"]["required"]["nodeSelectorTerms"]
        if (
            not metadata.get("uid")
            or metadata.get("deletionTimestamp")
            or volume["metadata"].get("deletionTimestamp")
            or volume["metadata"].get("name") != spec["volumeName"]
            or not volume["metadata"].get("uid")
            or volume["status"]["phase"] != "Bound"
            or volume_spec["persistentVolumeReclaimPolicy"] != "Retain"
            or volume_spec["storageClassName"] != self.storage_class
            or volume_spec["accessModes"] != ["ReadWriteOnce"]
            or (reference["uid"], reference["namespace"], reference["name"])
            != (metadata["uid"], metadata["namespace"], metadata["name"])
            or not terms
            or any(
                {"key": "kubernetes.io/hostname", "operator": "In", "values": [node]}
                not in term.get("matchExpressions", [])
                for term in terms
            )
        ):
            raise ValueError("Neutral volume identity, retention or node affinity differs")
        return volume
