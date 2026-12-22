"""Install and observe database controllers and retained storage."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, TypedDict, Unpack

from .. import (  # noqa: TID252  Use the selected archive.
    Readiness,
    contains,
    fingerprint,
    reference,
)
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..isolated import Lifecycle, Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as profiles  # noqa: TID252  Use the selected archive.
from ..network import compat as controllers  # noqa: TID252  Use the selected archive.
from ..network import require_profile  # noqa: TID252  Use the selected archive.
from ._assets import CONTROLLERS, MANAGER, Assets
from ._pins import STORAGE_CLASS, STORAGE_SETTINGS

type Document = dict[str, Any]


DelegationTarget = profiles.DelegationTarget
MINIMAL_PROFILE = profiles.MINIMAL_PROFILE
type Groups = dict[str, list[Document]]


class _InstallOptions(TypedDict, total=False):
    source: Document | None
    record_created: Callable[[Document], None] | None


_ORDER = ("cert-manager", "cnpg", "barman")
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


def _verify(item: Document, actual: Document) -> None:
    if item["kind"] == "ClusterRole" and actual.get("aggregationRule"):
        raise ValueError("Unexpected aggregate database controller authority")
    if item["kind"] == "ConfigMap" and item.get("data", {}) != actual.get("data", {}):
        raise ValueError("Unexpected database controller configuration fields")
    if item["kind"] == "StorageClass":
        _storage_options(actual)
    _compare(item, actual)


def _storage_options(actual: Document) -> None:
    if any(actual.get(key) for key in ("parameters", "mountOptions", "allowedTopologies")) or any(
        actual["metadata"].get("annotations", {}).get(key) == "true"
        for key in (
            "storageclass.kubernetes.io/is-default-class",
            "storageclass.beta.kubernetes.io/is-default-class",
        )
    ):
        raise ValueError("Retained storage class exposure or provisioning options differ")


def _compare(item: Document, actual: Document) -> None:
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
        a = controllers.comparable_spec(item) if key == "spec" else item[key]
        b = controllers.comparable_spec(actual) if key == "spec" else actual.get(key)
        if not contains(a, b):
            raise ValueError(f"Database {item['kind']} {item['metadata']['name']} {key} drift")


def _installation(groups: Groups, documents: list[Document]) -> Document:
    ordered = [d for group in _ORDER for d in groups[group]]
    names = [d["metadata"]["name"] for d in ordered if d["kind"] == "Deployment"]
    if sorted(names) != sorted(CONTROLLERS):
        raise ValueError("Database capability resource missing or unexpected controller")
    storage = [item for item in documents if item["kind"] == "StorageClass"]
    if (
        len(storage) != 1
        or storage[0]["metadata"]["name"] != STORAGE_CLASS
        or not contains(STORAGE_SETTINGS, storage[0])
    ):
        raise ValueError("Retained storage class exposure or provisioning options differ")
    _storage_options(storage[0])
    if documents != [*ordered, storage[0]]:
        raise ValueError("Database installation inventory differs")
    return storage[0]


@dataclass(frozen=True)
class Database:
    """Operate the selected database capability on an explicitly bound target."""

    assets: Assets
    lifecycle: Lifecycle
    kube: Callable[..., str]
    create_identified: Callable[..., Document]
    network_health: Callable[[Target], Document]
    bounded_storage_config: Callable[[Document], Document]

    def inventory(
        self, target: DelegationTarget, documents: list[Document]
    ) -> dict[tuple[str, str, str | None], Document]:
        """Inventory owned resources and detect drift before writes.

        Refuse any request to inventory Secret payloads.
        """
        if not documents:
            return {}
        if any(item["kind"] == "Secret" for item in documents):
            raise ValueError("Database inventory never admits Secrets")
        raw = self.kube(target, ["get", "-f", "-", "--ignore-not-found", "-o", "json"], documents)
        data = json.loads(raw) if raw.strip() else {"items": []}
        found = {reference(item): item for item in data.get("items", [data])}
        for item in documents:
            actual = found.get(reference(item))
            if actual is None:
                continue
            if actual["metadata"].get("deletionTimestamp") or any(
                actual["metadata"].get("labels", {}).get(key) != value
                for key, value in (
                    item["metadata"].get("labels") or self.assets.labels(target)
                ).items()
            ):
                raise ValueError("Foreign, deleting or incompatible database capability resource")
            if item["kind"] == "CustomResourceDefinition" and fingerprint(item) != fingerprint(
                actual
            ):
                raise ValueError(
                    "Database API schema differs; explicit compatibility review required"
                )
        return found

    def apply_objects(self, target: Target, documents: list[Document]) -> None:
        """Use the dedicated field manager without forcing conflicts."""
        if documents:
            self.kube(
                target,
                ["apply", "--server-side", "--field-manager=" + MANAGER, "-f", "-"],
                documents,
                request_timeout=120,
            )

    def verify_driver(
        self,
        target: Target,
        documents: list[Document],
        *,
        docker_host: str | None = None,
        worker: str | None = None,
    ) -> Document:
        """Qualify the existing kind provisioner without modifying it."""
        config_evidence = {}
        for kind, name in (
            ("StorageClass", "standard"),
            ("Deployment", "local-path-provisioner"),
            ("ConfigMap", "local-path-config"),
        ):
            expected = next(
                d for d in documents if d["kind"] == kind and d["metadata"]["name"] == name
            )
            args = ["get", kind, name, "-o", "json"]
            if kind != "StorageClass":
                args = ["-n", "local-path-storage", *args]
            actual = json.loads(self.kube(target, args))
            config_evidence.update(self._driver_part(target, expected, actual))
        self.kube(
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
        free = self.lifecycle.runtime.command(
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
        self,
        target: Target,
        documents: list[Document],
        capacity: Document,
        *,
        source: Document | None = None,
    ) -> dict[str, Any]:
        """Compare controller and storage state without inferring data retention."""
        found = self.inventory(target, documents)
        for item in documents:
            actual = found.get(reference(item))
            if actual is None:
                raise ValueError("Database capability resource missing")
            _verify(item, actual)
            if item["kind"] == "Deployment":
                controllers.verify_pod_template(item, actual)
                self._rollout(target, item)
            if item["kind"] == "Certificate":
                self.kube(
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
            "incarnation": self.lifecycle.runtime.incarnation(target),
            **(self.lifecycle.source_identity(target) if source is None else source),
            "versions": {k: v["version"] for k, v in self.assets.selection()["assets"].items()},
            "controllerReadiness": "observed",
            "storageClass": STORAGE_CLASS,
            "accessModes": ["ReadWriteOnce"],
            "reclaimPolicy": STORAGE_SETTINGS["reclaimPolicy"],
            "bindingMode": STORAGE_SETTINGS["volumeBindingMode"],
            "volumeExpansion": STORAGE_SETTINGS["allowVolumeExpansion"],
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

    def materialize(
        self, target: Target
    ) -> tuple[dict[str, list[Document]], list[Document], Document]:
        """Render the selected operators and verify inherited kind storage."""
        require_profile(target)
        release = self.assets.selection()
        assets = self.assets.download(release=release, staged=target.release_cache)
        groups = self.assets.render(target, assets, release=release)
        documents = [item for docs in groups.values() for item in docs] + [
            self.assets.storage_class(target, release=release)
        ]
        return groups, documents, self.verify_driver(target, assets["kind-storage"])

    def install(self, target: Target) -> Document:
        """Verify network and ownership before installing controllers."""
        require_profile(target)
        self.network_health(target)
        groups, documents, capacity = self.materialize(target)
        return self.install_rendered(target, groups, documents, capacity)

    def install_rendered(
        self,
        target: Target,
        groups: dict[str, list[Document]],
        documents: list[Document],
        capacity: Document,
        **options: Unpack[_InstallOptions],
    ) -> Document:
        """Install verified assets on the caller's already bound target.

        A create recorder selects a fresh installation and receives API
        identities as they are created. An occupied identity stops the
        operation without updating the existing resource.
        """

        record_created = options.get("record_created")

        def write(resources: list[Document]) -> None:
            """Record create responses for fresh targets or apply on the owned path."""
            if record_created is None:
                self.apply_objects(target, resources)
            else:
                for item in resources:
                    record_created(self.create_identified(target, item, manager=MANAGER))

        storage = _installation(groups, documents)
        # Query certificate APIs after cert-manager CRDs exist.
        builtins = [item for item in documents if item["kind"] in BUILTINS]
        found = self.inventory(target, builtins)
        if record_created is not None and found:
            raise ValueError("Database installation requires vacant resource identities")
        if existing := found.get(reference(storage)):
            _verify(storage, existing)
        if any(item["kind"] not in BUILTINS for item in documents) and all(
            reference(item) in found
            for item in documents
            if item["kind"] == "CustomResourceDefinition"
        ):
            self.inventory(target, documents)
        for group in _ORDER:
            self._install_group(
                target, groups[group], found, write, fresh=record_created is not None
            )
        write([storage])
        return self.observe(target, documents, capacity, source=options.get("source"))

    def _install_group(
        self,
        target: Target,
        selected: list[Document],
        found: dict[tuple[str, str, str | None], Document],
        write: Callable[[list[Document]], None],
        *,
        fresh: bool,
    ) -> None:
        schemas = [d for d in selected if d["kind"] == "CustomResourceDefinition"]
        for item in schemas:
            if reference(item) not in found:
                write([item])
        if schemas:
            self.kube(
                target,
                [
                    "wait",
                    "--for=condition=Established",
                    *["crd/" + item["metadata"]["name"] for item in schemas],
                    "--timeout=90s",
                ],
            )
        custom = [d for d in selected if d["kind"] not in BUILTINS]
        existing = self.inventory(target, custom)
        if fresh and existing:
            raise ValueError("Database installation requires vacant custom resource identities")
        write([d for d in selected if d["kind"] == "Namespace"])
        write([d for d in selected if d["kind"] not in {"Namespace", "CustomResourceDefinition"}])
        for item in selected:
            if item["kind"] == "Deployment":
                self._rollout(target, item)

    def _rollout(self, target: Target, item: Document) -> None:
        Readiness(partial(self.kube, target), profiles.deadline).controller(item)

    def health(self, target: Target) -> Document:
        """Observe owned resources without writing."""
        require_profile(target)
        self.lifecycle.health(target)
        _, documents, capacity = self.materialize(target)
        return self.observe(target, documents, capacity)

    def _driver_part(self, target: Target, expected: Document, actual: Document) -> Document:
        kind = expected["kind"]
        config_evidence: Document = {}
        if kind == "StorageClass":
            if any(
                actual.get(key) != expected.get(key)
                for key in ("provisioner", "reclaimPolicy", "volumeBindingMode")
            ):
                raise ValueError("Kind default storage capability differs")
        elif kind == "ConfigMap":
            data = expected["data"]
            if target.profile == MINIMAL_PROFILE:
                data = self.bounded_storage_config(data)
                config_evidence = {
                    "configurationDigest": admission.digest(data),
                    "configurationUID": actual["metadata"]["uid"],
                }
            if actual.get("data") != data:
                raise ValueError("Kind storage setup, teardown or path differs; no implicit repair")
        elif not contains(
            controllers.comparable_spec(expected), controllers.comparable_spec(actual)
        ):
            raise ValueError("Kind storage provisioner configuration differs")
        return config_evidence

    def operator(self, target: Target) -> tuple[Document, Document]:
        """Resolve the reviewed and live CNPG deployment before UID-guarded removal."""
        groups = self.assets.render(target, self.assets.download())
        (desired,) = (d for d in groups["cnpg"] if d["kind"] == "Deployment")
        live = self.inventory(target, [desired]).get(reference(desired))
        if live is None or not live["metadata"].get("uid"):
            raise ValueError("Database capability resource missing")
        _verify(desired, live)
        controllers.verify_pod_template(desired, live)
        return desired, live
