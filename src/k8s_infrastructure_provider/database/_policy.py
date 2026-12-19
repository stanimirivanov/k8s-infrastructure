"""Enforce database namespace opt-in, quotas and storage admission."""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from typing import Any

from .. import contains, reference  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as profiles  # noqa: TID252  Use the selected archive.
from ..network import require_profile  # noqa: TID252  Use the selected archive.
from ._operations import Database
from ._pins import STORAGE_CLASS

type Document = dict[str, Any]

LABEL = profiles.LABEL
DelegationTarget = profiles.DelegationTarget


class _Compiling(ValueError):
    """The API server has not yet observed this generation."""


def _validate(target: DelegationTarget, namespaces: tuple[str, ...]) -> None:
    if not namespaces or len(namespaces) > 16 or len(set(namespaces)) != len(namespaces):
        raise ValueError("Explicit distinct database namespaces required")
    if any(
        not ns.startswith(target.consumer + "-")
        or not re.fullmatch(r"[a-z][a-z0-9-]{0,61}[a-z0-9]", ns)
        for ns in namespaces
    ):
        raise ValueError("Database namespace must belong to the selected consumer")


def _check(item: Document, actual: Document | None) -> None:
    if actual is None or not contains(item["spec"], actual.get("spec")):
        raise ValueError("Database namespace storage enforcement missing or changed")
    if item["kind"] == "ResourceQuota" and item["spec"] != actual["spec"]:
        raise ValueError("Database storage quota scope differs")
    if item["kind"] == "ValidatingAdmissionPolicyBinding" and actual["spec"].get("matchResources"):
        raise ValueError("Database admission binding was narrowed")
    if item["kind"] == "ValidatingAdmissionPolicy":
        constraints = actual["spec"].get("matchConstraints", {})
        if any(
            constraints.get(key)
            for key in ("namespaceSelector", "objectSelector", "excludeResourceRules")
        ):
            raise ValueError("Database admission scope was narrowed")
        status = actual.get("status", {})
        if status.get("observedGeneration") != actual["metadata"]["generation"]:
            raise _Compiling("Database storage admission type checking incomplete")
        if status.get("typeChecking", {}).get("expressionWarnings"):
            raise ValueError("Database storage admission type checking failed")


@dataclass(frozen=True)
class Policy:
    """Apply opt-in namespace quotas and verify the full scope of native admission."""

    database: Database

    def objects(self, target: DelegationTarget, namespaces: tuple[str, ...]) -> list[Document]:
        """Build storage admission and quotas for opted-in namespaces."""
        _validate(target, namespaces)
        digest = hashlib.sha256(json.dumps(sorted(namespaces)).encode()).hexdigest()[:32]
        stamp = {
            **self.database.assets.labels(target),
            "k8s-infrastructure.io/database-delegation": digest,
        }
        result: list[Document] = [
            {
                "apiVersion": "v1",
                "kind": "ResourceQuota",
                "metadata": {"name": "database-storage", "namespace": ns, "labels": stamp},
                "spec": {"hard": {"requests.storage": "8Gi", "persistentvolumeclaims": "4"}},
            }
            for ns in namespaces
        ]
        name = target.consumer + "-database-storage"
        # The Kubernetes 1.35 admission type checker cannot resolve the
        # allOf reference for resources. Keep dynamic field lookup limited
        # to this object. Native qualification tests allowed and refused
        # requests, including fractional sizes.
        pvc = (
            "has(object.spec.storageClassName) && object.spec.storageClassName == '"
            + STORAGE_CLASS
            + "'"
            " && object.spec.accessModes == ['ReadWriteOnce']"
            " && has(object.spec.resources) && has(dyn(object.spec.resources).requests)"
            " && 'storage' in dyn(object.spec.resources).requests"
            " && dyn(object.spec.resources).requests['storage'].matches('^[1-4]Gi$')"
        )
        cluster = (
            "has(object.spec.storage) && has(object.spec.storage.storageClass)"
            " && object.spec.storage.storageClass == '" + STORAGE_CLASS + "'"
            " && object.spec.storage.size.matches('^[1-4]Gi$')"
            " && object.spec.instances >= 1 && object.spec.instances <= 2"
            " && (!has(object.spec.backup) || !has(object.spec.backup.barmanObjectStore))"
        )
        # Use separate schemas so CEL can type-check both resources.
        # A union would reference Cluster-only fields on a typed PVC.
        for suffix, group, resource, expression in (
            ("pvc", "", "persistentvolumeclaims", pvc),
            ("cluster", "postgresql.cnpg.io", "clusters", cluster),
        ):
            policy_name = name + "-" + suffix
            result.append(
                {
                    "apiVersion": "admissionregistration.k8s.io/v1",
                    "kind": "ValidatingAdmissionPolicy",
                    "metadata": {"name": policy_name, "labels": stamp},
                    "spec": {
                        "failurePolicy": "Fail",
                        "matchConstraints": {
                            "resourceRules": [
                                {
                                    "apiGroups": [group],
                                    "apiVersions": ["v1"],
                                    "operations": ["CREATE", "UPDATE"],
                                    "resources": [resource],
                                    "scope": "Namespaced",
                                }
                            ]
                        },
                        "matchConditions": [
                            {
                                "name": "delegated-database-namespace",
                                "expression": "request.namespace in "
                                + json.dumps(list(namespaces)),
                            }
                        ],
                        "validations": [
                            {
                                "expression": expression,
                                "message": "Database storage requires local-retained RWO, whole 1-4Gi claims, at most two instances, and plugin-based backups",
                            }
                        ],
                    },
                }
            )
            result.append(
                {
                    "apiVersion": "admissionregistration.k8s.io/v1",
                    "kind": "ValidatingAdmissionPolicyBinding",
                    "metadata": {"name": policy_name, "labels": stamp},
                    "spec": {"policyName": policy_name, "validationActions": ["Deny"]},
                }
            )
        return result

    def inspect_namespaces(self, target: Target, namespaces: tuple[str, ...]) -> None:
        """Require the selected consumer label on each delegated namespace."""
        require_profile(target)
        _validate(target, namespaces)
        for name in namespaces:
            namespace = json.loads(
                self.database.kube(target, ["get", "namespace", name, "-o", "json"])
            )
            if (
                namespace["metadata"].get("deletionTimestamp")
                or namespace["metadata"].get("labels", {}).get(LABEL) != target.consumer
            ):
                raise ValueError(
                    "Database namespace is foreign, deleting or not explicitly delegated"
                )

    def health(self, target: Target, namespaces: tuple[str, ...]) -> Document:
        """Observe owned resources without writing."""
        self.inspect_namespaces(target, namespaces)
        desired = self.objects(target, namespaces)
        found = self.database.inventory(target, desired)
        for item in desired:
            actual = found.get(reference(item))
            _check(item, actual)
        return {
            "databaseNamespaces": namespaces,
            "maximumClaimRequest": "4Gi",
            "namespaceStorageRequests": "8Gi",
            "maximumClaims": 4,
            "physicalQuotaEnforced": False,
        }

    def configure(self, target: Target, namespaces: tuple[str, ...]) -> Document:
        """Apply the owned policy and wait for API-server enforcement."""
        self.inspect_namespaces(target, namespaces)
        desired = self.objects(target, namespaces)
        self.database.inventory(target, desired)
        self.database.apply_objects(target, desired)
        # Wait for the API server to finish compiling CEL.

        deadline = time.monotonic() + 60
        while True:
            try:
                return self.health(target, namespaces)
            except _Compiling:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(2)
