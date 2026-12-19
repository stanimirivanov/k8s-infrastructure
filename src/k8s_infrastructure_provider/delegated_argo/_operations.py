"""Operate on a single reviewed delegation with target-scoped Kubernetes access."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .. import fingerprint, reference  # noqa: TID252  Use the selected archive.
from ..database import Policy  # noqa: TID252  Use the selected archive.
from ..isolated import Lifecycle, Target, compat  # noqa: TID252  Use the selected archive.
from ._assets import Assets
from ._delegation import LABEL, Delegation
from ._render import Renderer
from ._security import verify_ownership, verify_security

type Document = dict[str, Any]

type Key = tuple[str, str, str | None]
FIELD_MANAGER = "k8s-infrastructure-delegated-argo"
NETWORK_PROFILES = compat.NETWORK_PROFILES


def _compiled(policy: Document, actual: Document) -> bool:
    status = actual.get("status", {})
    if status.get("typeChecking", {}).get("expressionWarnings"):
        raise ValueError("Admission policy type checking failed; no release authority granted")
    generation = actual.get("metadata", {}).get("generation")
    if not generation or status.get("observedGeneration") != generation:
        return False
    verify_ownership(policy, actual)
    verify_security(policy, actual)
    return True


def _progress(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


@dataclass(frozen=True)
class Authority:
    """Install, observe and remove controller-specific namespace grants."""

    assets: Assets
    renderer: Renderer
    lifecycle: Lifecycle
    database: Policy
    kube: Callable[..., str]

    def _identity(self, target: Target, delegation: Delegation) -> None:
        if target.consumer != delegation.consumer:
            raise ValueError(
                "Delegation must select the exact consumer and public namespace/template lists"
            )

    def _scope(self, target: Target, delegation: Delegation) -> None:
        self._identity(target, delegation)
        if delegation.database_namespaces:
            self.database.database.health(target)
            self.database.health(target, delegation.database_namespaces)

    def read_resources(self, target: Target, documents: list[Document]) -> dict[Key, Document]:
        """Batch public objects. For Secrets request metadata only, never credential bytes."""
        public = [item for item in documents if item["kind"] != "Secret"]
        found: dict[Key, Document] = {}
        if public:
            raw = self.kube(target, ["get", "-f", "-", "--ignore-not-found", "-o", "json"], public)
            # kubectl succeeds with no output when every requested object is absent.
            # Only this successful empty response means an empty inventory; malformed
            # nonempty JSON and command failures must still stop the preflight.
            output = json.loads(raw) if raw.strip() else {"items": []}
            for item in output.get("items", [output] if output.get("kind") != "List" else []):
                found[reference(item)] = item
        for item in documents:
            if item["kind"] != "Secret":
                continue
            _, name, namespace = reference(item)
            if namespace is None:
                raise ValueError("Controller Secrets must be namespaced")
            output = self.kube(
                target,
                [
                    "-n",
                    namespace,
                    "get",
                    "secret",
                    name,
                    "--ignore-not-found",
                    "-o",
                    "jsonpath={.metadata}",
                ],
            )
            if output.strip():
                found[reference(item)] = {"kind": "Secret", "metadata": json.loads(output)}
        return found

    def namespaces_delegated(self, target: Target, delegation: Delegation) -> dict[str, str]:
        """Consumer bootstrap owns namespaces; provider only binds explicitly granted roles."""
        identities = {}
        for namespace in (*delegation.workload_namespaces, delegation.managed):
            value = json.loads(self.kube(target, ["get", "namespace", namespace, "-o", "json"]))
            metadata = value.get("metadata", {})
            if (
                metadata.get("name") != namespace
                or metadata.get("deletionTimestamp")
                or not metadata.get("uid")
                or any(
                    metadata.get("labels", {}).get(key) != expected
                    for key, expected in {
                        LABEL: delegation.consumer,
                        "app.kubernetes.io/managed-by": delegation.consumer,
                    }.items()
                )
            ):
                raise ValueError(
                    "Missing consumer-owned namespace delegation; provider will not create/adopt it"
                )
            identities[namespace] = metadata["uid"]
        return identities

    def inventory(
        self, target: Target, shared: list[Document], documents: list[Document], *, complete: bool
    ) -> dict[Key, Document]:
        """Compare the live ownership and shared API schemas before any writes."""
        found = self.read_resources(target, [*shared, *documents])
        for expected in [*shared, *documents]:
            actual = found.get(reference(expected))
            if actual is None:
                if complete:
                    raise ValueError("Delegated Argo resource is missing; readiness is incomplete")
                continue
            verify_ownership(expected, actual)
            if expected in shared and fingerprint(expected) != fingerprint(actual):
                raise ValueError(
                    "Shared Argo API schema/priority differs; explicit compatibility review required"
                )
        return found

    def apply(self, target: Target, delegation: Delegation) -> dict[str, Any]:
        """Install missing shared APIs, then admission before roles."""
        self._scope(target, delegation)
        if target.profile not in ("isolated-argo-local", *NETWORK_PROFILES):
            raise ValueError(
                "Delegated Argo requires the explicit isolated-argo-local profile; no implicit resizing or adoption"
            )
        _progress("Verifying consumer target and namespace delegation...")
        self.lifecycle.health(target)
        self.namespaces_delegated(target, delegation)
        shared, documents = self.renderer.render(
            delegation, self.assets.download_assets(), networking=target.profile in NETWORK_PROFILES
        )
        found = self.inventory(target, shared, documents, complete=False)
        missing = [item for item in shared if reference(item) not in found]
        _progress(
            f"Shared Argo API preflight: {len(shared) - len(missing)} compatible, {len(missing)} absent.",
        )
        if missing:
            # Establish large CRDs sequentially: parallel schema compilation can
            # saturate a bounded local API server during first install.
            for item in missing:
                self.write(target, [item])
        schemas = [
            "crd/" + item["metadata"]["name"]
            for item in shared
            if item["kind"] == "CustomResourceDefinition"
        ]
        if schemas:
            self.kube(target, ["wait", "--for=condition=Established", *schemas, "--timeout=60s"])
        # Admission is established before submission Roles exist. All ownership
        # checks precede the first write; a failure retains partial state.
        for kinds in (
            {"Namespace"},
            {"ValidatingAdmissionPolicy"},
            {"ValidatingAdmissionPolicyBinding"},
        ):
            self.write(target, [item for item in documents if item["kind"] in kinds])
        self.verify_admission(target, documents)
        _progress(
            "Admission type checking passed; applying scoped controllers and delegated roles...",
        )
        self.write(
            target,
            [
                item
                for item in documents
                if item["kind"]
                not in {
                    "Namespace",
                    "ValidatingAdmissionPolicy",
                    "ValidatingAdmissionPolicyBinding",
                }
            ],
        )
        return self.observe(target, delegation, shared, documents)

    def write(self, target: Target, documents: list[Document]) -> None:
        """Use bounded server-side apply without forcing conflicts."""
        if documents:
            self.kube(
                target,
                ["apply", "--server-side", f"--field-manager={FIELD_MANAGER}", "-f", "-"],
                documents,
                # Initial CRD schema compilation may exceed normal API latency on
                # the bounded local control plane; the operation remains finite.
                request_timeout=120
                if any(item["kind"] == "CustomResourceDefinition" for item in documents)
                else 30,
            )

    def verify_admission(self, target: Target, documents: list[Document]) -> None:
        """Require current type checking without warnings."""
        bindings = [
            item for item in documents if item["kind"] == "ValidatingAdmissionPolicyBinding"
        ]
        if bindings:
            found_bindings = self.inventory(target, [], bindings, complete=True)
            for binding in bindings:
                verify_security(binding, found_bindings[reference(binding)])
        policies = [item for item in documents if item["kind"] == "ValidatingAdmissionPolicy"]
        deadline = time.monotonic() + 60
        while True:
            found = self.read_resources(target, policies)
            if all(_compiled(policy, found.get(reference(policy), {})) for policy in policies):
                return
            if time.monotonic() >= deadline:
                raise ValueError(
                    "Admission policy type checking timed out; no release authority granted"
                )
            time.sleep(2)

    def health(self, target: Target, delegation: Delegation) -> dict[str, Any]:
        """Observe the selected consumer and its controller inventory."""
        self._scope(target, delegation)
        self.lifecycle.health(target)
        self.namespaces_delegated(target, delegation)
        shared, documents = self.renderer.render(
            delegation, self.assets.download_assets(), networking=target.profile in NETWORK_PROFILES
        )
        return self.observe(target, delegation, shared, documents)

    def observe(
        self,
        target: Target,
        delegation: Delegation,
        shared: list[Document],
        documents: list[Document],
    ) -> Document:
        """Verify live security fields, rollouts and admission compilation."""
        found = self.inventory(target, shared, documents, complete=True)
        for item in documents:
            actual = found[reference(item)]
            verify_security(item, actual)
            if item["kind"] in {"Deployment", "StatefulSet"}:
                pod = actual["spec"]["template"]["spec"]
                if any(pod.get(key, False) for key in ("hostNetwork", "hostPID", "hostIPC")) or any(
                    c.get("securityContext", {}).get("privileged", False) for c in pod["containers"]
                ):
                    raise ValueError("Unexpected privileged controller workload")
                self.kube(
                    target,
                    [
                        "-n",
                        item["metadata"]["namespace"],
                        "rollout",
                        "status",
                        f"{item['kind'].lower()}/{item['metadata']['name']}",
                        "--timeout=300s",
                    ],
                )
        self.verify_admission(target, documents)
        return {
            "consumer": delegation.consumer,
            "cluster": target.name,
            "context": target.context,
            "incarnation": self.lifecycle.runtime.incarnation(target),
            **self.lifecycle.source_identity(target),
            "gitopsNamespace": delegation.gitops,
            "controllerNamespace": delegation.controllers,
            "managedNamespace": delegation.managed,
            "instanceID": delegation.consumer,
            "delegationDigest": delegation.digest,
            "versions": {key: value["version"] for key, value in self.assets.selection().items()},
            "controllerReadiness": "observed",
            "admissionCompilation": "observed",
            "liveAuthorizationAndExecution": "requires separate qualify action",
            "resourceEnvelope": {
                "controllerPods": 9,
                "requestsCpu": "450m",
                "requestsMemory": "576Mi",
                "limitsCpu": "4500m",
                "limitsMemory": "3456Mi",
            },
            "notQualified": [
                "network isolation",
                "trusted ingress",
                "SSO/token issuance",
                "step-level approval",
                "persistent audit/archive/backup",
                "consumer product release",
            ],
        }

    def remove(self, target: Target, delegation: Delegation, confirmation: str | None) -> Document:
        """Remove one instance, retaining shared APIs, Secrets and all consumer records."""
        if confirmation != f"{target.name}/argo":
            raise ValueError("Instance removal requires exact --confirm-remove <cluster>/argo")
        self._identity(target, delegation)
        self.lifecycle.owned(target)
        self.namespaces_delegated(target, delegation)
        shared, documents = self.renderer.render(
            delegation, self.assets.download_assets(), networking=target.profile in NETWORK_PROFILES
        )
        found = self.inventory(target, shared, documents, complete=False)
        workflows = json.loads(
            self.kube(target, ["-n", delegation.managed, "get", "workflows", "-o", "json"])
        )
        if any(
            item.get("status", {}).get("phase") not in {"Succeeded", "Failed", "Error"}
            for item in workflows.get("items", [])
        ):
            raise ValueError(
                "Nonterminal workflows remain; stop/inspect through reviewed consumer operations first"
            )
        # Remove delegated access first, controllers next, and admission last.
        selected = [item for item in documents if item["kind"] not in {"Namespace", "Secret"}]
        selected.sort(
            key=lambda item: (
                0
                if item["kind"] == "RoleBinding"
                else 2
                if item["kind"].startswith("ValidatingAdmission")
                else 1
            )
        )
        self._delete(target, selected, found)
        # Retention is deliberate; never remove shared APIs or sweep a namespace.
        return {
            "consumer": delegation.consumer,
            "outcome": "instance-removal-requested",
            "retained": [
                "shared APIs and PriorityClass",
                "namespaces",
                "Secrets",
                "consumer WorkflowTemplates and workflow/evidence records",
            ],
        }

    def _delete(self, target: Target, selected: list[Document], found: dict[Key, Document]) -> None:
        plurals = {
            "RoleBinding": "rolebindings",
            "Role": "roles",
            "ServiceAccount": "serviceaccounts",
            "ConfigMap": "configmaps",
            "Deployment": "deployments",
            "StatefulSet": "statefulsets",
            "Service": "services",
            "NetworkPolicy": "networkpolicies",
            "ValidatingAdmissionPolicy": "validatingadmissionpolicies",
            "ValidatingAdmissionPolicyBinding": "validatingadmissionpolicybindings",
        }
        for item in selected:
            actual = found.get(reference(item))
            if actual is None:
                continue
            uid = actual["metadata"].get("uid")
            if not isinstance(uid, str) or not uid:
                raise ValueError("Instance removal requires an observed UID")
            namespace = item["metadata"].get("namespace")
            prefix = "/api/v1" if item["apiVersion"] == "v1" else f"/apis/{item['apiVersion']}"
            path = (
                prefix
                + (f"/namespaces/{namespace}" if namespace else "")
                + f"/{plurals[item['kind']]}/{item['metadata']['name']}"
            )
            # Kubernetes verifies UID at deletion, so a replacement with the same
            # name cannot be deleted between the ownership read and the write.
            self.kube(
                target,
                ["delete", "--raw", path, "-f", "-"],
                input_data=json.dumps(
                    {
                        "apiVersion": "v1",
                        "kind": "DeleteOptions",
                        "preconditions": {"uid": uid},
                        "propagationPolicy": "Foreground",
                    }
                ).encode(),
            )
