"""Explicit fresh-profile CNI installation and read-only capability observation."""

from __future__ import annotations

import json
import socket
import sys
import time
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
from typing import Any

from .. import (  # noqa: TID252  Use the selected archive.
    Readiness,
    contains,
    fingerprint,
    quantity,
    reference,
)
from ..isolated import (  # noqa: TID252  Use the selected archive.
    Lifecycle,
    Target,
)
from ..isolated import compat as profiles  # noqa: TID252  Use the selected archive.
from ._assets import MANAGER, SELECTION_LABEL, Assets, ownership_labels

type Document = dict[str, Any]

MINIMAL_PROFILE = profiles.MINIMAL_PROFILE
NETWORK_PROFILES = profiles.NETWORK_PROFILES


def require_profile(target: Target) -> int:
    """Reject replacement of a different CNI profile."""
    if target.profile not in NETWORK_PROFILES or target.https_port is None:
        raise ValueError(
            "Networking requires an explicit reviewed network profile; no CNI replacement"
        )
    return target.https_port


def listener_available(target: Target) -> None:
    """Preflight only; Docker must atomically reserve this same port during creation."""
    port = require_profile(target)
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", port))
        except OSError:
            raise ValueError(
                "Reviewed HTTPS listener is occupied; no automatic port substitution"
            ) from None


def verify_pod_template(expected: Document, actual: Document) -> None:
    """Defaults cannot hide injected credentials, privileges, mounts or arguments."""
    wanted, pod = expected["spec"]["template"]["spec"], actual["spec"]["template"]["spec"]
    for key in (
        "hostNetwork",
        "hostPID",
        "hostIPC",
        "serviceAccountName",
        "securityContext",
        "volumes",
        "initContainers",
        "hostAliases",
    ):
        if key not in wanted and pod.get(key) not in (None, False, {}, []):
            raise ValueError("Unexpected network controller pod authority")
    for a, b in zip(
        [*wanted["containers"], *wanted.get("initContainers", [])],
        [*pod["containers"], *pod.get("initContainers", [])],
        strict=True,
    ):
        for key in (
            "image",
            "command",
            "args",
            "env",
            "envFrom",
            "volumeMounts",
            "resources",
            "securityContext",
        ):
            if key not in a and b.get(key) not in (None, {}, []):
                raise ValueError("Unexpected network container configuration or authority")
            if key == "securityContext" and a.get(key, {}) != b.get(key, {}):
                raise ValueError("Network container security context differs")


def comparable_spec(item: Document, *, minimal: bool = False) -> Document:
    """Normalize only observed API serialization of controller pod fields.

    Kubernetes canonicalizes whole CPU quantities to strings and omits false
    mount flags, zero probe delays and null template annotations. Minimal
    budgets compare exact millicores and bytes after API canonicalization.
    """
    spec: Document = deepcopy(item["spec"])
    if item["kind"] in {"Deployment", "DaemonSet"}:
        metadata = spec["template"].setdefault("metadata", {})
        if metadata.get("annotations") in (None, {}):
            metadata["annotations"] = None
        pod = spec["template"]["spec"]
        for container in [*pod["containers"], *pod.get("initContainers", [])]:
            _normalize(container, minimal=minimal)
    return spec


def _normalize(container: Document, *, minimal: bool) -> None:
    for budget in container.get("resources", {}).values():
        cpu = budget.get("cpu")
        if minimal:
            for resource in {"cpu", "memory"} & budget.keys():
                budget[resource] = quantity(str(budget[resource]), cpu=resource == "cpu")
        elif type(cpu) is int:
            budget["cpu"] = str(cpu)
        elif (
            isinstance(cpu, str)
            and cpu.endswith("m")
            and cpu[:-1].isdigit()
            and int(cpu[:-1]) % 1000 == 0
        ):
            budget["cpu"] = str(int(cpu[:-1]) // 1000)
    for mount in container.get("volumeMounts", []):
        mount.setdefault("readOnly", False)
    for name in ("livenessProbe", "readinessProbe", "startupProbe"):
        if name in container:
            container[name].setdefault("initialDelaySeconds", 0)


def _verify(target: Target, item: Document, actual: Document) -> None:
    for key in ("spec", "rules", "roleRef", "subjects", "data"):
        expected_value = (
            comparable_spec(item, minimal=target.profile == MINIMAL_PROFILE)
            if key == "spec" and key in item
            else item.get(key)
        )
        actual_value = (
            comparable_spec(actual, minimal=target.profile == MINIMAL_PROFILE)
            if key == "spec" and key in actual
            else actual.get(key)
        )
        if key in item and not contains(expected_value, actual_value):
            raise ValueError(f"Network {item['kind']} {item['metadata']['name']} {key} drift")
    if item["kind"] == "ConfigMap" and item.get("data", {}) != actual.get("data", {}):
        raise ValueError("Unexpected Cilium configuration fields")
    if item["kind"] == "ClusterRole" and actual.get("aggregationRule"):
        raise ValueError("Unexpected aggregate network authority")


@dataclass(frozen=True)
class Network:
    """Install on journaled nodes and inspect the resulting provider resources."""

    assets: Assets
    lifecycle: Lifecycle
    kube: Callable[..., str]

    def inventory(
        self, target: Target, documents: list[Document]
    ) -> dict[tuple[str, str, str | None], Document]:
        """Read only public provider resources; credential payloads never enter inventory."""
        if any(item["kind"] == "Secret" for item in documents):
            raise ValueError("Networking inventory does not admit Secret payloads")
        raw = self.kube(target, ["get", "-f", "-", "--ignore-not-found", "-o", "json"], documents)
        result = json.loads(raw) if raw.strip() else {"items": []}
        found = {
            reference(item): item
            for item in result.get("items", [result] if result.get("kind") != "List" else [])
        }
        labels = None if target.profile == MINIMAL_PROFILE else self.assets.labels(target)
        for item in documents:
            actual = found.get(reference(item))
            if actual is None:
                continue
            reviewed_labels = (
                ownership_labels(target, item["metadata"]["labels"][SELECTION_LABEL])
                if labels is None
                else labels
            )
            if actual["metadata"].get("deletionTimestamp") or any(
                actual["metadata"].get("labels", {}).get(key) != value
                for key, value in reviewed_labels.items()
            ):
                raise ValueError(
                    "Foreign, deleting or incompatible network resource; no adoption or forced upgrade"
                )
            if item["kind"] == "CustomResourceDefinition" and fingerprint(item) != fingerprint(
                actual
            ):
                raise ValueError(
                    "Shared network schema differs; explicit compatibility review required"
                )
        return found

    def apply_objects(
        self, target: Target, documents: list[Document], *, owner: Document | None = None
    ) -> None:
        """Apply through the dedicated field manager without forcing conflicts."""
        if documents:
            if owner is not None:
                self.lifecycle.state.require_current(target, owner)
            self.kube(
                target,
                ["apply", "--server-side", f"--field-manager={MANAGER}", "-f", "-"],
                documents,
                request_timeout=120,
            )

    def install(self, target: Target) -> None:
        """Only called after the exact new-profile node IDs and incarnation are journaled."""
        require_profile(target)
        self._install(target, self.lifecycle.creation_owner(target))

    def _render(self, target: Target) -> tuple[list[Document], list[Document]]:
        cache = target.release_cache
        inputs = self.assets.download(staged=cache) if cache else self.assets.download()
        return self.assets.render(target, *inputs)

    def _install(self, target: Target, record: Document) -> None:
        self.require_fresh_cni(target)
        shared, documents = self._render(target)
        if self.lifecycle.creation_owner(target) != record:
            raise ValueError("Network ownership changed; inspect retained state")
        self.install_apis(target, shared, documents, owner=record)
        self.apply_objects(
            target, [item for item in documents if item["kind"] != "Namespace"], owner=record
        )
        self.observe(target, shared, documents)

    def require_fresh_cni(self, target: Target) -> None:
        """Reject existing incompatible networking before any write."""
        daemonsets = self.kube(
            target,
            ["-n", "kube-system", "get", "daemonsets", "-o", "jsonpath={.items[*].metadata.name}"],
        )
        if {"kindnet", "kube-proxy", "calico-node", "kube-flannel-ds"} & set(daemonsets.split()):
            raise ValueError("Existing CNI or kube-proxy detected; no in-place network replacement")

    def install_apis(
        self,
        target: Target,
        shared: list[Document],
        documents: list[Document],
        *,
        fresh: bool = False,
        owner: Document | None = None,
    ) -> None:
        """Use existing ownership and schema preflight before any network writes."""
        # GatewayClass cannot be queried before its API exists. Preflight every
        # built-in object and shared schema before the first mutation.
        builtins = [item for item in documents if item["kind"] != "GatewayClass"]
        found = self.inventory(target, [*shared, *builtins])
        if fresh and found:
            raise ValueError("Existing network resources prevent cold Cilium qualification")
        classes = [item for item in documents if item["kind"] == "GatewayClass"]
        class_api = next(
            item
            for item in shared
            if item["metadata"]["name"] == "gatewayclasses.gateway.networking.k8s.io"
        )
        if reference(class_api) in found:
            self.inventory(target, classes)
        sys.stdout.write(
            "Network ownership/schema preflight passed; installing missing shared APIs...\n"
        )
        sys.stdout.flush()
        for item in shared:
            if reference(item) not in found:
                self.apply_objects(target, [item], owner=owner)
        schemas = [f"crd/{item['metadata']['name']}" for item in shared]
        self.kube(target, ["wait", "--for=condition=Established", *schemas, "--timeout=60s"])
        # Preflight the new API before creating any class, even on first install.
        self.inventory(target, classes)
        self.apply_objects(
            target, [item for item in documents if item["kind"] == "Namespace"], owner=owner
        )

    def observe(
        self,
        target: Target,
        shared: list[Document],
        documents: list[Document],
        *,
        source: Document | None = None,
    ) -> dict[str, Any]:
        """Compare the installed inventory and report controller readiness only."""
        found = self.inventory(target, [*shared, *documents])
        for item in [*shared, *documents]:
            actual = found.get(reference(item))
            if actual is None:
                raise ValueError("Network resource missing; no readiness pass")
            _verify(target, item, actual)
            if item["kind"] == "ValidatingAdmissionPolicy":
                self._policy(target, item, actual)
            if item["kind"] in {"Deployment", "DaemonSet"}:
                verify_pod_template(item, actual)
                self.wait_controller(target, item)
        self.kube(
            target, ["wait", "--for=condition=Accepted", "gatewayclass/cilium", "--timeout=90s"]
        )
        release = self.assets.selection()
        return {
            "profile": target.profile,
            "cluster": target.name,
            "context": target.context,
            "incarnation": self.lifecycle.runtime.incarnation(target),
            **(self.lifecycle.source_identity(target) if source is None else source),
            "ciliumVersion": release["cilium"]["version"],
            "gatewayAPIVersion": release["gateway"]["version"],
            "gatewayClass": "cilium",
            "listener": {
                "address": "127.0.0.1",
                "hostPort": target.https_port,
                "gatewayPort": 8443,
            },
            "controllerReadiness": "observed",
            "trafficAndTLS": "requires separate qualify action",
            "trust": "consumer-owned certificate Secret; explicit public CA bundle; no automatic host trust",
            **(
                {
                    "resourceEnvelope": {
                        "controllerPods": 5,
                        "requestsCPU": "350m",
                        "requestsMemory": "768Mi",
                    }
                }
                if target.profile != MINIMAL_PROFILE
                else {}
            ),
            "notQualified": [
                "consumer product",
                "browser/OS trust installation",
                "production DNS/ACME",
                "persistent storage",
                "shared-host performance isolation",
            ],
        }

    def health(self, target: Target) -> dict[str, Any]:
        """Observe owned infrastructure independently of traffic qualification."""
        require_profile(target)
        self.lifecycle.health(target)
        return self.observe(target, *self._render(target))

    def resume(self, target: Target) -> Document:
        """Explicit recovery of this exact partially provisioned CNI profile, never ensure repair."""
        require_profile(target)
        with target.mutation():
            record = self.lifecycle.creation_owner(target)
            self._install(target, record)
            return self.lifecycle.finish_creation(target, record)

    def wait_controller(self, target: Target, item: Document) -> None:
        """Use the operation deadline for the native rollout."""
        Readiness(partial(self.kube, target), profiles.deadline).controller(item)

    def _policy(self, target: Target, item: Document, actual: Document) -> None:
        deadline = time.monotonic() + 60
        while True:
            status = actual.get("status", {})
            if status.get("typeChecking", {}).get("expressionWarnings"):
                raise ValueError("Gateway admission type checking failed; no readiness pass")
            generation = actual["metadata"].get("generation")
            if generation is not None and status.get("observedGeneration") == generation:
                break
            if time.monotonic() >= deadline:
                raise ValueError("Gateway admission type checking is incomplete")
            time.sleep(2)
            actual = json.loads(
                self.kube(
                    target,
                    [
                        "get",
                        "validatingadmissionpolicy",
                        item["metadata"]["name"],
                        "-o",
                        "json",
                    ],
                )
            )
