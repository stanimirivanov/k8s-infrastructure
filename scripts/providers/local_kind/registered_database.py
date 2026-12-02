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
from ...capabilities.delegated_argo.policy import resource
from ...kube.objects import reference
from ...local_kind import ROOT
from .kubernetes import create_identified, kube
from .minimal_demo.database.probes import cnpg_admission
from .minimal_demo.network import owner_uid
from .profile import Target
from .runtime import remaining_timeout

POSTGRES_SELECTION = Path("clusters/local-kind/kind-perfeng-checkout/database.json")
SUT = {"perfeng.io/node-type": "sut"}
FIXTURE_NAMESPACE = "perfeng-checkout-database-qual"


@dataclass(frozen=True)
class Selection:
    """Hold verified capability manifests and the neutral image selection."""

    release: dict
    groups: dict[str, list[dict]]
    documents: list[dict]
    driver: list[dict]
    postgres_image: str


def prepare(target: Target) -> Selection:
    """Load the selected PostgreSQL image and verify all provider assets."""
    choice = json.loads((ROOT / POSTGRES_SELECTION).read_bytes())
    if set(choice) != {"postgresImage"} or not re.fullmatch(
        r"ghcr\.io/cloudnative-pg/postgresql:17\.[0-9]+-[0-9]{12}-standard-trixie@sha256:[a-f0-9]{64}",
        choice["postgresImage"],
    ):
        raise ValueError("Checkout qualification requires a pinned PostgreSQL 17 image")
    release_bytes = assets.RELEASE_FILE.read_bytes()
    release = assets.selection(release_bytes)
    verified = assets.download_bounded(release_bytes, timeout=remaining_timeout(180))
    groups = assets.render(target, verified, release=release, worker_labels=SUT)
    documents = [item for group in groups.values() for item in group] + [
        assets.storage_class(target, release=release)
    ]
    return Selection(release, groups, documents, verified["kind-storage"], choice["postgresImage"])


def require_vacant(target: Target, selected: Selection) -> None:
    """Refuse an existing installation or ambiguous fixture before writes."""
    builtins = [item for item in selected.documents if item["kind"] in database.BUILTINS]
    if database.inventory(target, builtins):
        raise ValueError("Checkout database resources already exist; inspect before recovery")
    if probes.get(target, FIXTURE_NAMESPACE, "namespace", FIXTURE_NAMESPACE):
        raise ValueError("Checkout database fixture namespace exists; inspect before recovery")


def verify_installed(target: Target, selected: Selection, recorded: list[dict]) -> None:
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
    controller_placement(target, selected)
    cnpg_admission(target, postgres_image=selected.postgres_image)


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
            [pod] = [pod for pod in pods["items"] if owner_uid(pod) in owners]
            node = f"{target.name}-{'control-plane' if namespace == 'cert-manager' else 'worker2'}"
            expected_image = item["spec"]["template"]["spec"]["containers"][0]["image"]
            containers = pod["spec"]["containers"]
            if (
                pod["metadata"].get("deletionTimestamp")
                or pod["spec"].get("nodeName") != node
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


def qualify(
    target: Target, *, selected: Selection, record_created: Callable[[dict], None], docker_host: str
) -> dict:
    """Prove provider readiness and neutral PostgreSQL persistence on the SUT."""
    require_vacant(target, selected)
    capacity = database.verify_driver(
        target, selected.driver, docker_host=docker_host, worker=target.name + "-worker2"
    )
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
    record_created(create_identified(target, resource("Namespace", namespace, None)))
    cluster = probes.cluster(target, namespace)
    cluster["spec"]["imageName"] = selected.postgres_image
    cluster["spec"]["affinity"]["nodeSelector"].update(SUT)
    primary_cluster = create_identified(target, cluster)
    record_created(primary_cluster)
    primary = probes.primary(target, namespace)
    pod = probes.get(target, namespace, "pod", primary)
    node = target.name + "-worker2"
    if (
        pod["spec"].get("nodeName") != node
        or [c["image"] for c in pod["spec"]["containers"] if c["name"] == "postgres"]
        != [selected.postgres_image]
        or owner_uid(pod) != primary_cluster["metadata"]["uid"]
    ):
        raise ValueError("Neutral PostgreSQL image, ownership or SUT placement differs")
    version = probes.sql(target, namespace, primary, "SHOW server_version_num;")
    if not version.isdecimal() or int(version) // 10000 != 17:
        raise ValueError("Neutral PostgreSQL did not report the reviewed major")
    claim = probes.get(target, namespace, "pvc", primary)
    volume = probes.bound_volume(target, claim, node=node)
    record_created(claim)
    record_created(volume)
    marker = primary_cluster["metadata"]["uid"]
    # Kubernetes owns these UIDs. Keep SQL inputs within the UUID alphabet.
    if not re.fullmatch(r"[a-f0-9-]{36}", marker):
        raise ValueError("Neutral PostgreSQL fixture has an invalid UID")
    probes.sql(
        target,
        namespace,
        primary,
        f"CREATE TABLE neutral_persistence(marker text PRIMARY KEY); "
        f"INSERT INTO neutral_persistence VALUES ('{marker}');",
    )
    if probes.sql(target, namespace, primary, "SELECT marker FROM neutral_persistence;") != marker:
        raise ValueError("Neutral PostgreSQL read returned a different marker")
    retained = probes.retention(
        target, namespace, marker, node=node, node_selector=SUT, record_created=record_created
    )
    return {
        "artifactPins": selected.release,
        "controllers": controllers,
        "cnpgAdmission": admissions,
        "storageClass": installed["storageClass"],
        "accessModes": installed["accessModes"],
        "reclaimPolicy": installed["reclaimPolicy"],
        "bindingMode": installed["bindingMode"],
        "volumeExpansion": installed["volumeExpansion"],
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
