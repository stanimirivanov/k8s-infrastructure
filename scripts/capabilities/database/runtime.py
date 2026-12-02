"""Install and observe database controllers and retained storage."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from ...kube.objects import contains, fingerprint, reference
from ...providers.local_kind import lifecycle as consumer_lifecycle
from ...providers.local_kind import runtime as consumer_runtime
from ...providers.local_kind.kubernetes import create_identified, kube
from ...providers.local_kind.profile import MINIMAL_PROFILE, DelegationTarget, Target
from ..network.runtime import (
    comparable_spec,
    require_profile,
    verify_pod_template,
)
from ..network.runtime import (
    health as network_health,
)
from .assets import (
    MANAGER,
    download,
    labels,
    render,
    selection,
    storage_class,
)

BUILTINS = {
    "Namespace",
    "CustomResourceDefinition",
    "ServiceAccount",
    "Role",
    "RoleBinding",
    "ClusterRole",
    "ClusterRoleBinding",
    "ConfigMap",
    "Service",
    "Deployment",
    "MutatingWebhookConfiguration",
    "ValidatingWebhookConfiguration",
    "StorageClass",
    "ResourceQuota",
    "ValidatingAdmissionPolicy",
    "ValidatingAdmissionPolicyBinding",
}


def inventory(target: DelegationTarget, documents: list[dict]) -> dict[tuple, dict]:
    """Inventory owned resources and detect drift before writes.

    Refuse any request to inventory Secret payloads.
    """
    if not documents:
        return {}
    if any(item["kind"] == "Secret" for item in documents):
        raise ValueError("Database inventory never admits Secrets")
    raw = kube(target, ["get", "-f", "-", "--ignore-not-found", "-o", "json"], documents)
    data = json.loads(raw) if raw.strip() else {"items": []}
    found = {reference(item): item for item in data.get("items", [data])}
    for item in documents:
        actual = found.get(reference(item))
        if actual is None:
            continue
        if actual["metadata"].get("deletionTimestamp") or any(
            actual["metadata"].get("labels", {}).get(key) != value
            for key, value in item["metadata"].get("labels", labels(target)).items()
        ):
            raise ValueError("Foreign, deleting or incompatible database capability resource")
        if item["kind"] == "CustomResourceDefinition" and fingerprint(item) != fingerprint(actual):
            raise ValueError("Database API schema differs; explicit compatibility review required")
    return found


def apply_objects(target: Target, documents: list[dict]) -> None:
    if documents:
        kube(
            target,
            ["apply", "--server-side", "--field-manager=" + MANAGER, "-f", "-"],
            documents,
            request_timeout=120,
        )


def verify_driver(
    target: Target,
    documents: list[dict],
    *,
    docker_host: str | None = None,
    worker: str | None = None,
) -> dict:
    """Qualify the existing kind provisioner without modifying it."""
    config_evidence = {}
    for kind, name in (
        ("StorageClass", "standard"),
        ("Deployment", "local-path-provisioner"),
        ("ConfigMap", "local-path-config"),
    ):
        expected = next(d for d in documents if d["kind"] == kind and d["metadata"]["name"] == name)
        args = ["get", kind, name, "-o", "json"]
        if kind != "StorageClass":
            args = ["-n", "local-path-storage", *args]
        actual = json.loads(kube(target, args))
        if kind == "StorageClass":
            if any(
                actual.get(key) != expected.get(key)
                for key in ("provisioner", "reclaimPolicy", "volumeBindingMode")
            ):
                raise ValueError("Kind default storage capability differs")
        elif kind == "ConfigMap":
            data = expected["data"]
            if target.profile == MINIMAL_PROFILE:
                from ...providers.local_kind.minimal_demo.foundation import bounded_storage_config

                data = bounded_storage_config(data)
                from ..host_admission.policy import digest

                config_evidence = {
                    "configurationDigest": digest(data),
                    "configurationUID": actual["metadata"]["uid"],
                }
            if actual.get("data") != data:
                raise ValueError("Kind storage setup, teardown or path differs; no implicit repair")
        elif not contains(comparable_spec(expected), comparable_spec(actual)):
            raise ValueError("Kind storage provisioner configuration differs")
    kube(
        target,
        [
            "-n",
            "local-path-storage",
            "rollout",
            "status",
            "deployment/local-path-provisioner",
            "--timeout=120s",
        ],
    )
    # Report shared filesystem space independently of PVC accounting
    # and directory quotas. Keep host paths private.
    free = consumer_runtime.command(
        target,
        [
            "docker",
            *(
                ["--context", target.docker_context]
                if docker_host is None
                else ["--host", docker_host]
            ),
            "exec",
            worker or target.name + "-worker",
            "df",
            "-B1",
            "--output=avail",
            "/var",
        ],
    ).splitlines()
    available = int(free[-1].strip())
    if available < 4 * 1024**3:
        raise ValueError("Local backing filesystem has less than 4 GiB available")
    return {
        **config_evidence,
        "backingFilesystemAvailableBytes": available,
        "capacityReserved": False,
        "requestedCapacityHardEnforced": False,
        "failureDomain": "one kind node on one shared Docker host",
    }


def observe(
    target: Target, documents: list[dict], capacity: dict, *, source: dict | None = None
) -> dict[str, Any]:
    found = inventory(target, documents)
    for item in documents:
        actual = found.get(reference(item))
        if actual is None:
            raise ValueError("Database capability resource missing")
        if item["kind"] == "ClusterRole" and actual.get("aggregationRule"):
            raise ValueError("Unexpected aggregate database controller authority")
        if item["kind"] == "ConfigMap" and item.get("data", {}) != actual.get("data", {}):
            raise ValueError("Unexpected database controller configuration fields")
        if item["kind"] == "StorageClass" and (
            any(actual.get(key) for key in ("parameters", "mountOptions", "allowedTopologies"))
            or any(
                actual["metadata"].get("annotations", {}).get(key) == "true"
                for key in (
                    "storageclass.kubernetes.io/is-default-class",
                    "storageclass.beta.kubernetes.io/is-default-class",
                )
            )
        ):
            raise ValueError("Retained storage class exposure or provisioning options differ")
        for key in (
            "spec",
            "rules",
            "roleRef",
            "subjects",
            "data",
            "webhooks",
            "provisioner",
            "reclaimPolicy",
            "volumeBindingMode",
            "allowVolumeExpansion",
        ):
            if key not in item:
                continue
            a = comparable_spec(item) if key == "spec" else item[key]
            b = comparable_spec(actual) if key == "spec" else actual.get(key)
            if not contains(a, b):
                raise ValueError(f"Database {item['kind']} {item['metadata']['name']} {key} drift")
        if item["kind"] == "Deployment":
            verify_pod_template(item, actual)
            kube(
                target,
                [
                    "-n",
                    item["metadata"]["namespace"],
                    "rollout",
                    "status",
                    "deployment/" + item["metadata"]["name"],
                    "--timeout=300s",
                ],
            )
        if item["kind"] == "Certificate":
            kube(
                target,
                [
                    "-n",
                    item["metadata"]["namespace"],
                    "wait",
                    "--for=condition=Ready",
                    "certificate/" + item["metadata"]["name"],
                    "--timeout=120s",
                ],
            )
    return {
        "cluster": target.name,
        "context": target.context,
        "incarnation": consumer_runtime.incarnation(target),
        **(consumer_lifecycle.source_identity(target) if source is None else source),
        "versions": {k: v["version"] for k, v in selection()["assets"].items()},
        "controllerReadiness": "observed",
        "storageClass": "local-retained",
        "accessModes": ["ReadWriteOnce"],
        "reclaimPolicy": "Retain",
        "bindingMode": "WaitForFirstConsumer",
        "volumeExpansion": False,
        **capacity,
        "dataRetention": "requires separate native qualification",
        "backupIntegration": {
            "plugin": "barman-cloud.cloudnative-pg.io",
            "endpoint": "consumer-supplied verified HTTPS object store",
            "identity": "consumer-supplied namespace Secret references; cloud workload identity unqualified",
            "backupRestore": "consumer drill required; no bucket or backup created",
        },
        "providerRecovery": "Git/release inventory plus private kubeconfig/owner journal outside the application database; kind/host loss requires rebuild and external consumer backup",
        "notQualified": [
            "off-cluster recovery",
            "node or host loss",
            "HA",
            "production CSI",
            "backup credentials or workload identity",
            "consumer product",
        ],
    }


def materialize(target: Target) -> tuple[dict[str, list[dict]], list[dict], dict]:
    require_profile(target)
    assets = download()
    groups = render(target, assets)
    documents = [item for docs in groups.values() for item in docs] + [storage_class(target)]
    return groups, documents, verify_driver(target, assets["kind-storage"])


def install(target: Target) -> dict:
    """Verify network and ownership before installing controllers."""
    require_profile(target)
    network_health(target)
    groups, documents, capacity = materialize(target)
    return install_rendered(target, groups, documents, capacity)


def install_rendered(
    target: Target,
    groups: dict[str, list[dict]],
    documents: list[dict],
    capacity: dict,
    *,
    source: dict | None = None,
    record_created: Callable[[dict], None] | None = None,
) -> dict:
    """Install verified assets on the caller's already bound target.

    A create recorder selects a fresh installation and receives API
    identities as they are created. An occupied identity stops the
    operation without updating the existing resource.
    """

    def write(resources: list[dict]) -> None:
        if record_created is None:
            apply_objects(target, resources)
        else:
            for item in resources:
                record_created(create_identified(target, item, manager=MANAGER))

    # Query certificate APIs after cert-manager CRDs exist.
    builtins = [item for item in documents if item["kind"] in BUILTINS]
    found = inventory(target, builtins)
    if record_created is not None and found:
        raise ValueError("Database installation requires vacant resource identities")
    if any(item["kind"] not in BUILTINS for item in documents) and all(
        reference(item) in found for item in documents if item["kind"] == "CustomResourceDefinition"
    ):
        inventory(target, documents)
    for group in ("cert-manager", "cnpg", "barman"):
        selected = groups[group]
        schemas = [d for d in selected if d["kind"] == "CustomResourceDefinition"]
        for item in schemas:
            if reference(item) not in found:
                write([item])
            kube(
                target,
                [
                    "wait",
                    "--for=condition=Established",
                    "crd/" + item["metadata"]["name"],
                    "--timeout=90s",
                ],
            )
        custom = [d for d in selected if d["kind"] not in BUILTINS]
        existing = inventory(target, custom)
        if record_created is not None and existing:
            raise ValueError("Database installation requires vacant custom resource identities")
        write([d for d in selected if d["kind"] == "Namespace"])
        write([d for d in selected if d["kind"] not in {"Namespace", "CustomResourceDefinition"}])
        for item in selected:
            if item["kind"] == "Deployment":
                kube(
                    target,
                    [
                        "-n",
                        item["metadata"]["namespace"],
                        "rollout",
                        "status",
                        "deployment/" + item["metadata"]["name"],
                        "--timeout=300s",
                    ],
                )
    write([storage_class(target)])
    return observe(target, documents, capacity, source=source)


def health(target: Target) -> dict:
    require_profile(target)
    consumer_lifecycle.health(target)
    _, documents, capacity = materialize(target)
    return observe(target, documents, capacity)
