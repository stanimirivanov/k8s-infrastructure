"""Install and qualify the database capability on a separate checkout."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ...capabilities.database import assets
from ...capabilities.database import qualification as probes
from ...capabilities.database import runtime as database
from ...capabilities.database.pins import CHECKOUT_SUT, checkout_selection
from ...capabilities.delegated_argo.policy import resource
from ...capabilities.network.assets import RELEASE_FILE as NETWORK_RELEASE_FILE
from ...kube.objects import reference
from ...local_kind import ROOT
from .kubernetes import create_identified, kube
from .minimal_demo.database.probes import cnpg_admission
from .minimal_demo.network import owner_uid
from .profile import Target
from .runtime import remaining_timeout

POSTGRES_SELECTION = Path("clusters/local-kind/kind-perfeng-checkout/database.json")
FIXTURE_NAMESPACE = "perfeng-checkout-database-qual"


@dataclass(frozen=True)
class Selection:
    """Hold verified capability manifests and the neutral image selection."""

    reviewed: dict
    groups: dict[str, list[dict]]
    documents: list[dict]
    driver: list[dict]

    @property
    def postgres_image(self) -> str:
        return self.reviewed["images"]["postgres"]


def prepare(target: Target) -> Selection:
    """Load the selected PostgreSQL image and verify all provider assets."""
    release_bytes = assets.RELEASE_FILE.read_bytes()
    release = assets.selection(release_bytes)
    reviewed = checkout_selection(
        (ROOT / POSTGRES_SELECTION).read_bytes(),
        release,
        NETWORK_RELEASE_FILE.read_bytes(),
        target.name,
    )
    verified = assets.download_bounded(release_bytes, timeout=remaining_timeout(180))
    groups = assets.render(target, verified, release=release, worker_labels=CHECKOUT_SUT)
    documents = [item for group in groups.values() for item in group] + [
        assets.storage_class(target, release=release)
    ]
    return Selection(reviewed, groups, documents, verified["kind-storage"])


def require_vacant(target: Target, selected: Selection) -> None:
    """Refuse an existing installation or ambiguous fixture before writes."""
    builtins = [item for item in selected.documents if item["kind"] in database.BUILTINS]
    if database.inventory(target, builtins):
        raise ValueError("Checkout database resources already exist; inspect before recovery")
    if probes.get(target, FIXTURE_NAMESPACE, "namespace", FIXTURE_NAMESPACE):
        raise ValueError("Checkout database fixture namespace exists; inspect before recovery")


def verify_installed(
    target: Target, selected: Selection, recorded: list[dict], original: dict, *, docker_host: str
) -> dict:
    """Verify recorded provider UIDs and current readiness without applying resources."""
    expected = {
        (item["kind"], item["name"], item.get("namespace")): item["uid"] for item in recorded
    }
    actual = database.inventory(target, selected.documents)
    if len(actual) != len(selected.documents) or any(
        item["metadata"]["uid"] != expected.get(key) for key, item in actual.items()
    ):
        raise ValueError("Qualified checkout database ownership differs from the private receipt")
    database.observe(target, selected.documents, {}, source={})
    return {
        "controllers": controller_placement(target, selected),
        "cnpgAdmission": cnpg_admission(target, postgres_image=selected.postgres_image),
        "storageCapacity": storage_capacity(target, selected, docker_host=docker_host),
        "currentFixtureIdentities": verify_fixtures(target, selected, expected, original),
    }


def controller_placement(target: Target, selected: Selection) -> dict:
    """Observe every ready controller Pod on its approved checkout node."""
    deployments = [item for item in selected.documents if item["kind"] == "Deployment"]
    actual = database.inventory(target, deployments)
    evidence = {}
    for namespace in ("cert-manager", "cnpg-system"):
        replicas = json.loads(kube(target, ["-n", namespace, "get", "replicasets", "-o", "json"]))
        pods = json.loads(kube(target, ["-n", namespace, "get", "pods", "-o", "json"]))
        for item in deployments:
            _, name, space = reference(item)
            if space != namespace:
                continue
            uid = actual[reference(item)]["metadata"]["uid"]
            owners = {
                replica["metadata"]["uid"]
                for replica in replicas["items"]
                if owner_uid(replica) == uid
            }
            [pod] = [
                pod
                for pod in pods["items"]
                if owner_uid(pod) in owners and not pod["metadata"].get("deletionTimestamp")
            ]
            key = (
                "certManager"
                if namespace == "cert-manager"
                else "barman"
                if name == "barman-cloud"
                else "cnpg"
            )
            node = selected.reviewed["placement"][key]
            expected_image = item["spec"]["template"]["spec"]["containers"][0]["image"]
            containers = pod["spec"]["containers"]
            if (
                pod["spec"].get("nodeName") != node
                or [container["image"] for container in containers] != [expected_image]
                or not any(
                    condition["type"] == "Ready" and condition["status"] == "True"
                    for condition in pod["status"]["conditions"]
                )
            ):
                raise ValueError(
                    "Checkout database controller image, placement or readiness differs"
                )
            evidence[name] = {
                "deploymentUID": uid,
                "podUID": pod["metadata"]["uid"],
                "node": node,
                "image": expected_image,
                "ready": True,
            }
    return evidence


def storage_capacity(target: Target, selected: Selection, *, docker_host: str) -> dict:
    """Observe inherited provisioner configuration and SUT filesystem space."""
    return database.verify_driver(
        target,
        selected.driver,
        docker_host=docker_host,
        worker=selected.reviewed["placement"]["postgresAndRetentionFixtures"],
    )


def postgres_fixture(target: Target, selected: Selection, cluster: dict) -> tuple[dict, dict, dict]:
    """Require a ready primary owned by this Cluster and its exact mounted claim."""
    primary = probes.primary(target, FIXTURE_NAMESPACE, created_cluster=cluster)
    pod = probes.get(target, FIXTURE_NAMESPACE, "pod", primary)
    claim = probes.get(target, FIXTURE_NAMESPACE, "pvc", primary)
    node = selected.reviewed["placement"]["postgresAndRetentionFixtures"]
    uid = cluster["metadata"]["uid"]
    if (
        pod["metadata"].get("deletionTimestamp")
        or pod["spec"].get("nodeName") != node
        or [c["image"] for c in pod["spec"]["containers"] if c["name"] == "postgres"]
        != [selected.postgres_image]
        or owner_uid(pod) != uid
        or not any(
            c["type"] == "Ready" and c["status"] == "True" for c in pod["status"]["conditions"]
        )
    ):
        raise ValueError("Neutral PostgreSQL image, ownership, readiness or SUT placement differs")
    if not any(
        owner.get("uid") == uid for owner in claim.get("metadata", {}).get("ownerReferences", [])
    ) or not any(
        storage.get("persistentVolumeClaim", {}).get("claimName") == claim["metadata"]["name"]
        for storage in pod["spec"]["volumes"]
    ):
        raise ValueError("Neutral PostgreSQL claim ownership differs")
    return pod, claim, probes.bound_volume(target, claim, node=node)


def verify_fixtures(
    target: Target, selected: Selection, recorded: dict[tuple, str], original: dict
) -> dict:
    """Observe current bindings without repeating the original retention operation."""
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
    pod, claim, volume = postgres_fixture(target, selected, cluster)
    original_postgres, retention = original["postgres"], original["retention"]
    rebound = probes.get_identified(
        target,
        namespace,
        "pvc",
        {
            "metadata": {"name": "retained-read", "uid": retention["reboundClaimUID"]},
        },
    )
    retained_volume = probes.bound_volume(
        target, rebound, node=selected.reviewed["placement"]["postgresAndRetentionFixtures"]
    )
    if (
        claim["metadata"]["uid"] != original_postgres["claimUID"]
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
    target: Target, *, selected: Selection, record_created: Callable[[dict], None], docker_host: str
) -> dict:
    """Prove provider readiness and neutral PostgreSQL persistence on the SUT."""
    require_vacant(target, selected)
    node = selected.reviewed["placement"]["postgresAndRetentionFixtures"]
    capacity = storage_capacity(target, selected, docker_host=docker_host)
    installed = database.install_rendered(
        target,
        selected.groups,
        selected.documents,
        capacity,
        source={},
        record_created=record_created,
    )
    admissions = cnpg_admission(target, postgres_image=selected.postgres_image)
    controllers = controller_placement(target, selected)
    namespace = FIXTURE_NAMESPACE
    fixture_namespace = create_identified(target, resource("Namespace", namespace, None))
    record_created(fixture_namespace)
    probes.get_identified(target, namespace, "namespace", fixture_namespace)
    cluster = probes.cluster(target, namespace)
    cluster["spec"]["imageName"] = selected.postgres_image
    cluster["spec"]["affinity"]["nodeSelector"].update(CHECKOUT_SUT)
    cluster["spec"]["env"] = [probes.POD_UID_ENV]
    primary_cluster = create_identified(target, cluster)
    record_created(primary_cluster)
    pod, claim, volume = postgres_fixture(target, selected, primary_cluster)
    record_created(pod)
    record_created(claim)
    record_created(volume)

    def sql(statement: str) -> str:
        probes.get_identified(target, namespace, "clusters.postgresql.cnpg.io", primary_cluster)
        probes.get_identified(target, namespace, "pvc", claim)
        probes.get_identified(target, namespace, "pod", pod)
        return probes.sql(
            target, namespace, pod["metadata"]["name"], statement, pod_uid=pod["metadata"]["uid"]
        )

    version = sql("SHOW server_version_num;")
    if not version.isdecimal() or int(version) // 10000 != 17:
        raise ValueError("Neutral PostgreSQL did not report the reviewed major")
    marker = primary_cluster["metadata"]["uid"]
    # Kubernetes owns these UIDs. Keep SQL inputs within the UUID alphabet.
    if not re.fullmatch(r"[a-f0-9-]{36}", marker):
        raise ValueError("Neutral PostgreSQL fixture has an invalid UID")
    sql(
        f"CREATE TABLE neutral_persistence(marker text PRIMARY KEY); "
        f"INSERT INTO neutral_persistence VALUES ('{marker}');",
    )
    if sql("SELECT marker FROM neutral_persistence;") != marker:
        raise ValueError("Neutral PostgreSQL read returned a different marker")
    probes.get_identified(target, namespace, "namespace", fixture_namespace)
    retained = probes.checkout_retention(
        target,
        namespace,
        marker,
        node=node,
        node_selector=CHECKOUT_SUT,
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
            "serverVersionNum": int(version),
            "podUID": pod["metadata"]["uid"],
            "node": node,
            "claimUID": claim["metadata"]["uid"],
            "volumeUID": volume["metadata"]["uid"],
            "readWrite": True,
        },
        "retention": retained,
    }
