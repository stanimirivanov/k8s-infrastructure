"""Distinguish a disposable persistence proof from backup and recovery acceptance."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Unpack

from ._probes import LABEL, POD_UID_ENV, Probes, Target
from ._retention import Rebind, Reservation

type Document = dict[str, Any]


def _progress(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


@dataclass(frozen=True)
class Qualification[T: Target]:
    """Check independent restart, operator removal and retained-volume evidence."""

    probes: Probes[T]
    health: Callable[[T], Document]
    configure: Callable[[T, tuple[str, ...]], Document]
    operator: Callable[[T], tuple[Document, Document]]
    apply_objects: Callable[[T, list[Document]], None]

    def checkout_retention(
        self, target: T, namespace: str, marker: str, **options: Unpack[Reservation]
    ) -> Document:
        """Reserve the replacement by UID and record the created identities."""
        return Rebind(self.probes, target, namespace, options).run(marker)

    def retention(self, target: T, namespace: str, marker: str) -> Document:
        """Use the same guarded rebind on the isolated worker."""
        result = self.checkout_retention(
            target,
            namespace,
            marker,
            node=target.name + "-worker",
            node_selector=None,
            record_created=lambda _: None,
            probe_image=self.probes.probe_image(),
        )
        return {key: result[key] for key in ("ownerAndPVCDeletion", "volumeUID")}

    def qualify(self, target: T) -> Document:
        """Probe storage persistence and retention on a neutral target."""
        result = self.health(target)
        namespace = target.consumer + "-database-qual"
        if self.probes.get(target, namespace, "namespace", namespace):
            raise ValueError("Neutral database namespace exists; inspect before retry")
        self.probes.kube(
            target,
            ["create", "-f", "-"],
            [
                {
                    "apiVersion": "v1",
                    "kind": "Namespace",
                    "metadata": {
                        "name": namespace,
                        "labels": {
                            LABEL: target.consumer,
                            "app.kubernetes.io/managed-by": target.consumer,
                        },
                    },
                }
            ],
        )
        self.configure(target, (namespace,))
        self.probes.admission(target, namespace)
        _progress(
            "Storage admission and ObjectStore API checks passed; provisioning neutral PostgreSQL...",
        )
        desired = self.probes.cluster(target, namespace)
        desired["spec"]["env"] = [POD_UID_ENV]
        cluster = self.probes.create_identified(target, desired)
        marker = uuid.uuid4()
        pod = self._restart(target, namespace, cluster, marker)
        _progress("PostgreSQL restart persistence passed; checking controller-independent data...")
        self._without_operator(target, namespace, pod, str(marker))
        retained = self.retention(target, namespace, str(marker))
        final = self.health(target)
        return {
            **result,
            "controllerReadiness": final["controllerReadiness"],
            "dataRetention": "observed",
            "postgresRestartPersistence": "observed",
            "operatorRemovalPersistence": "observed",
            "retentionEvidence": retained,
            "pluginAPI": "native ObjectStore server dry-run and plugin certificate/controller readiness; backup execution unqualified",
            "fixtureRetention": "retained for inspection; only explicitly confirmed whole-target disposal destroys data",
        }

    def _restart(self, target: T, namespace: str, cluster: Document, marker: uuid.UUID) -> Document:
        name = self.probes.primary(target, namespace, created_cluster=cluster)
        pod = self._pod(target, namespace, name, cluster)
        uid = pod["metadata"]["uid"]
        claim = self.probes.get(target, namespace, "pvc", name)
        volume = self.probes.bound_volume(target, claim, node=target.name + "-worker")
        self.probes.sql(
            target,
            namespace,
            name,
            "CREATE TABLE neutral_persistence(marker text PRIMARY KEY); INSERT INTO neutral_persistence VALUES ('"  # noqa: S608  Only a locally generated UUID enters this statement.
            + str(marker)
            + "');",
            pod_uid=uid,
        )
        self.probes.uid_delete(target, pod)
        replacement = self.probes.primary(
            target, namespace, different_uid=uid, created_cluster=cluster
        )
        current = self._pod(target, namespace, replacement, cluster)
        rebound = self.probes.get_identified(target, namespace, "pvc", claim)
        if (
            replacement != name
            or current["metadata"]["uid"] == uid
            or self.probes.bound_volume(target, rebound, node=target.name + "-worker")["metadata"][
                "uid"
            ]
            != volume["metadata"]["uid"]
        ):
            raise ValueError("Neutral PostgreSQL storage or replacement identity differs")
        if self._read(target, namespace, current) != str(marker):
            raise ValueError("PostgreSQL restart lost neutral data")
        return current

    def _pod(self, target: T, namespace: str, name: str, cluster: Document) -> Document:
        pod = self.probes.get(target, namespace, "pod", name)
        meta = pod["metadata"]
        if (
            meta.get("deletionTimestamp")
            or not meta.get("uid")
            or not any(
                owner["uid"] == cluster["metadata"]["uid"]
                for owner in meta.get("ownerReferences", [])
            )
            or not any(
                v.get("persistentVolumeClaim", {}).get("claimName") == name
                for v in pod["spec"]["volumes"]
            )
        ):
            raise ValueError("Neutral PostgreSQL primary ownership or claim differs")
        return pod

    def _read(self, target: T, namespace: str, pod: Document) -> str:
        return self.probes.sql(
            target,
            namespace,
            pod["metadata"]["name"],
            "SELECT marker FROM neutral_persistence;",
            pod_uid=pod["metadata"]["uid"],
        )

    def _without_operator(self, target: T, namespace: str, pod: Document, marker: str) -> None:
        operator, actual = self.operator(target)
        self.probes.uid_delete(target, actual)
        resource = "deployment/" + operator["metadata"]["name"]
        self.probes.kube(
            target, ["-n", "cnpg-system", "wait", "--for=delete", resource, "--timeout=180s"]
        )
        if self._read(target, namespace, pod) != marker:
            raise ValueError("Controller removal lost neutral data")
        self.apply_objects(target, [operator])
        self.probes.kube(
            target, ["-n", "cnpg-system", "rollout", "status", resource, "--timeout=300s"]
        )
