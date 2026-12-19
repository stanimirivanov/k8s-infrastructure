"""Qualify neutral registered PostgreSQL and recheck the original storage identities."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ._probes import POD_UID_ENV, Target, marker_statement
from ._qualification import Qualification

type Document = dict[str, Any]
type Key = tuple[str, str, str | None]
FIXTURE_NAMESPACE = "perfeng-checkout-database-qual"


class _Selection(Protocol):
    @property
    def reviewed(self) -> Document: ...
    @property
    def postgres_image(self) -> str: ...
    @property
    def selector(self) -> dict[str, str]: ...
    @property
    def node(self) -> str: ...


class _Provider[T, S](Protocol):
    def require_vacant(self, target: T, selected: S) -> None: ...
    def verify(self, target: T, selected: S, recorded: dict[Key, str]) -> None: ...
    def deployments(self, target: T, selected: S) -> list[tuple[Document, str]]: ...
    def storage_capacity(self, target: T, selected: S, *, docker_host: str) -> Document: ...
    def install(
        self,
        target: T,
        selected: S,
        capacity: Document,
        record_created: Callable[[Document], None],
    ) -> Document: ...


def _journal(recorded: list[Document]) -> dict[Key, str]:
    identities: dict[Key, str] = {}
    for item in recorded:
        key = (item["kind"], item["name"], item.get("namespace"))
        uid = item.get("uid")
        if not isinstance(uid, str) or not uid or key in identities:
            raise ValueError(
                "Qualified checkout database ownership differs from the private receipt"
            )
        identities[key] = uid
    return identities


def _ready(pod: Document) -> bool:
    return (
        bool(pod["metadata"].get("uid"))
        and not pod["metadata"].get("deletionTimestamp")
        and any(c["type"] == "Ready" and c["status"] == "True" for c in pod["status"]["conditions"])
    )


@dataclass(frozen=True)
class Checkout[T: Target, S: _Selection]:
    """Collect original SQL and rebind evidence, or observe a completed checkout read-only."""

    provider: _Provider[T, S]
    persistence: Qualification[T]
    cnpg_admission: Callable[..., Document]
    owner_uid: Callable[[Document], str | None]

    def require_vacant(self, target: T, selected: S) -> None:
        """Refuse an existing installation or ambiguous fixture before writes."""
        self.provider.require_vacant(target, selected)
        if self.persistence.probes.get(target, FIXTURE_NAMESPACE, "namespace", FIXTURE_NAMESPACE):
            raise ValueError("Checkout database fixture namespace exists; inspect before recovery")

    def verify_installed(
        self,
        target: T,
        selected: S,
        recorded: list[Document],
        original: Document,
        *,
        docker_host: str,
    ) -> Document:
        """Refresh readiness only, preserving the original write and deletion proof."""
        expected = _journal(recorded)
        if original["artifactPins"] != selected.reviewed:
            raise ValueError("Qualified checkout database pins differ from the private receipt")
        self.provider.verify(target, selected, expected)
        controllers = self.controller_placement(target, selected)
        if any(
            entry["deploymentUID"] != original["controllers"][name]["deploymentUID"]
            for name, entry in controllers.items()
        ):
            raise ValueError(
                "Qualified checkout database ownership differs from the private receipt"
            )
        return {
            "controllers": controllers,
            "cnpgAdmission": self.cnpg_admission(target, postgres_image=selected.postgres_image),
            "storageCapacity": self.provider.storage_capacity(
                target, selected, docker_host=docker_host
            ),
            "currentFixtureIdentities": self.verify_fixtures(target, selected, expected, original),
        }

    def controller_placement(self, target: T, selected: S) -> Document:
        """Resolve each controller through its active ReplicaSet and single ready Pod."""
        deployments = self.provider.deployments(target, selected)
        evidence = {}
        for namespace in ("cert-manager", "cnpg-system"):
            replicas = self._items(target, namespace, "replicasets")
            pods = self._items(target, namespace, "pods")
            for item, uid in deployments:
                if item["metadata"]["namespace"] != namespace:
                    continue
                name = item["metadata"]["name"]
                pod = self._controller_pod(uid, replicas, pods)
                key = {"cnpg-controller-manager": "cnpg", "barman-cloud": "barman"}.get(
                    name, "certManager"
                )
                node = selected.reviewed["placement"][key]
                image = item["spec"]["template"]["spec"]["containers"][0]["image"]
                if (
                    pod["spec"].get("nodeName") != node
                    or [c["image"] for c in pod["spec"]["containers"]] != [image]
                    or not _ready(pod)
                ):
                    raise ValueError(
                        "Checkout database controller image, placement or readiness differs"
                    )
                evidence[name] = {
                    "deploymentUID": uid,
                    "podUID": pod["metadata"]["uid"],
                    "node": node,
                    "image": image,
                    "ready": True,
                }
        if len(evidence) != len(deployments):
            raise ValueError("Checkout database controller image, placement or readiness differs")
        return evidence

    def _items(self, target: T, namespace: str, kind: str) -> list[Document]:
        response: Document = json.loads(
            self.persistence.probes.kube(target, ["-n", namespace, "get", kind, "-o", "json"])
        )
        return list(response["items"])

    def _controller_pod(self, uid: str, replicas: list[Document], pods: list[Document]) -> Document:
        owners = {
            replica["metadata"]["uid"]
            for replica in replicas
            if self.owner_uid(replica) == uid and not replica["metadata"].get("deletionTimestamp")
        }
        [pod] = [
            pod
            for pod in pods
            if self.owner_uid(pod) in owners and not pod["metadata"].get("deletionTimestamp")
        ]
        return pod

    def postgres_fixture(
        self, target: T, selected: S, cluster: Document
    ) -> tuple[Document, Document, Document]:
        """Require a ready primary owned by this Cluster and its exact mounted claim."""
        probes = self.persistence.probes
        primary = probes.primary(target, FIXTURE_NAMESPACE, created_cluster=cluster)
        pod = probes.get(target, FIXTURE_NAMESPACE, "pod", primary)
        claim = probes.get(target, FIXTURE_NAMESPACE, "pvc", primary)
        node = selected.node
        uid = cluster["metadata"]["uid"]
        if (
            not _ready(pod)
            or pod["spec"].get("nodeName") != node
            or [c["image"] for c in pod["spec"]["containers"] if c["name"] == "postgres"]
            != [selected.postgres_image]
            or self.owner_uid(pod) != uid
        ):
            raise ValueError(
                "Neutral PostgreSQL image, ownership, readiness or SUT placement differs"
            )
        if (
            claim["metadata"]["name"] != primary
            or claim["metadata"].get("namespace") != FIXTURE_NAMESPACE
            or not any(
                owner.get("uid") == uid
                for owner in claim.get("metadata", {}).get("ownerReferences", [])
            )
            or not any(
                storage.get("persistentVolumeClaim", {}).get("claimName")
                == claim["metadata"]["name"]
                for storage in pod["spec"]["volumes"]
            )
        ):
            raise ValueError("Neutral PostgreSQL claim ownership differs")
        return pod, claim, probes.bound_volume(target, claim, node=node)

    def verify_fixtures(
        self, target: T, selected: S, recorded: dict[Key, str], original: Document
    ) -> Document:
        """Observe current bindings without repeating the original retention operation."""
        probes = self.persistence.probes
        namespace = FIXTURE_NAMESPACE
        probes.get_identified(
            target,
            namespace,
            "namespace",
            {
                "metadata": {"name": namespace, "uid": recorded["Namespace", namespace, None]},
            },
        )
        cluster = {
            "metadata": {
                "name": "neutral-postgres",
                "uid": recorded["Cluster", "neutral-postgres", namespace],
            }
        }
        pod, claim, volume = self.postgres_fixture(target, selected, cluster)
        original_postgres, retention = original["postgres"], original["retention"]
        rebound = probes.get_identified(
            target,
            namespace,
            "pvc",
            {
                "metadata": {"name": "retained-read", "uid": retention["reboundClaimUID"]},
            },
        )
        retained_volume = probes.bound_volume(target, rebound, node=selected.node)
        if (
            any(
                recorded.get((kind, item["metadata"]["name"], space)) != item["metadata"]["uid"]
                for kind, item, space in (
                    ("PersistentVolumeClaim", claim, namespace),
                    ("PersistentVolumeClaim", rebound, namespace),
                    ("PersistentVolume", volume, None),
                    ("PersistentVolume", retained_volume, None),
                )
            )
            or recorded.get(("PersistentVolumeClaim", "retention-data", namespace))
            != retention["oldClaimUID"]
            or claim["metadata"]["uid"] != original_postgres["claimUID"]
            or volume["metadata"]["uid"] != original_postgres["volumeUID"]
            or retained_volume["metadata"]["uid"] != retention["volumeUID"]
        ):
            raise ValueError(
                "Qualified checkout fixture storage identity differs from the private receipt"
            )
        return {
            "postgresPodUID": pod["metadata"]["uid"],
            "postgresClaimUID": claim["metadata"]["uid"],
            "postgresVolumeUID": volume["metadata"]["uid"],
            "retainedClaimUID": rebound["metadata"]["uid"],
            "retainedVolumeUID": retained_volume["metadata"]["uid"],
        }

    def qualify(
        self,
        target: T,
        *,
        selected: S,
        record_created: Callable[[Document], None],
        docker_host: str,
    ) -> Document:
        """Prove provider readiness and neutral PostgreSQL persistence on the SUT."""
        self.require_vacant(target, selected)
        node = selected.node
        capacity = self.provider.storage_capacity(target, selected, docker_host=docker_host)
        installed = self.provider.install(target, selected, capacity, record_created)
        admissions = self.cnpg_admission(target, postgres_image=selected.postgres_image)
        controllers = self.controller_placement(target, selected)
        probes = self.persistence.probes
        namespace = FIXTURE_NAMESPACE
        fixture_namespace = probes.create_identified(
            target, {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": namespace}}
        )
        record_created(fixture_namespace)
        probes.get_identified(target, namespace, "namespace", fixture_namespace)
        cluster = probes.cluster(target, namespace)
        cluster["spec"]["imageName"] = selected.postgres_image
        cluster["spec"]["affinity"]["nodeSelector"].update(selected.selector)
        cluster["spec"]["env"] = [POD_UID_ENV]
        primary_cluster = probes.create_identified(target, cluster)
        record_created(primary_cluster)
        pod, claim, volume = self.postgres_fixture(target, selected, primary_cluster)
        record_created(pod)
        record_created(claim)
        record_created(volume)

        version = self._sql(target, primary_cluster, pod, claim)
        marker = primary_cluster["metadata"]["uid"]
        probes.get_identified(target, namespace, "namespace", fixture_namespace)
        retained = self.persistence.checkout_retention(
            target,
            namespace,
            marker,
            node=node,
            node_selector=selected.selector,
            record_created=record_created,
            probe_image=selected.reviewed["images"]["retentionProbe"],
        )
        return {
            "artifactPins": selected.reviewed,
            "controllers": controllers,
            "cnpgAdmission": admissions,
            "storageClass": installed["storageClass"],
            "accessModes": installed["accessModes"],
            "reclaimPolicy": installed["reclaimPolicy"],
            "bindingMode": installed["bindingMode"],
            "volumeExpansion": installed["volumeExpansion"],
            "storageCapacity": capacity,
            "fixtureEvidence": "original SQL write, read and retention qualification",
            "postgres": {
                "image": selected.postgres_image,
                "serverVersionNum": version,
                "podUID": pod["metadata"]["uid"],
                "node": node,
                "claimUID": claim["metadata"]["uid"],
                "volumeUID": volume["metadata"]["uid"],
                "readWrite": True,
            },
            "retention": retained,
        }

    def _sql(self, target: T, primary_cluster: Document, pod: Document, claim: Document) -> int:
        probes = self.persistence.probes
        namespace = FIXTURE_NAMESPACE

        def sql(statement: str) -> str:
            probes.get_identified(target, namespace, "clusters.postgresql.cnpg.io", primary_cluster)
            probes.get_identified(target, namespace, "pvc", claim)
            probes.get_identified(target, namespace, "pod", pod)
            return probes.sql(
                target,
                namespace,
                pod["metadata"]["name"],
                statement,
                pod_uid=pod["metadata"]["uid"],
            )

        version = sql("SHOW server_version_num;")
        if not version.isdecimal() or int(version) // 10000 != 17:
            raise ValueError("Neutral PostgreSQL did not report the reviewed major")
        marker = primary_cluster["metadata"]["uid"]
        sql(marker_statement(marker))
        if sql("SELECT marker FROM neutral_persistence;") != marker:
            raise ValueError("Neutral PostgreSQL read returned a different marker")
        return int(version)
