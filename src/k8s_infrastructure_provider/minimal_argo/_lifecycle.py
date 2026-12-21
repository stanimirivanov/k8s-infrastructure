"""Install dormant controllers and resume interrupted UID-bound transitions."""

from __future__ import annotations

import os
from collections.abc import Callable
from contextlib import AbstractContextManager
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from .. import contains, reference  # noqa: TID252  Use the selected archive.
from ..delegated_argo import Delegation  # noqa: TID252  Use the selected archive.
from ..delegated_argo import compat as delegated  # noqa: TID252  Use the selected archive.
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ..minimal_network import compat as network  # noqa: TID252  Use the selected archive.
from . import _inventory
from ._controllers import Controllers
from ._pods import observation, restored_initializers
from ._receipts import (
    INSTALLATION,
    SCHEMA,
    check_dormant_workload,
    check_installed_document,
    check_replica_checkpoint,
    receipt_path,
    summary,
)

type Document = dict[str, Any]


digest = admission.digest
labels = delegated.labels


class Assets(Protocol):
    def selection(self) -> dict[str, dict[str, str]]: ...
    def download_assets(self) -> dict[str, list[Document]]: ...


save_receipt = network.save_receipt
MINIMAL_PROFILE = isolated.MINIMAL_PROFILE


@dataclass(frozen=True)
class Lifecycle(Controllers):
    """Run a single requested transition under the supplied target lock."""

    identity: Callable[[Target], dict[str, str]]
    source_digest: Callable[[], str]
    assets: Assets
    render: Callable[..., tuple[list[Document], list[Document]]]
    now: Callable[[], int]
    staged_images: Callable[[Target, list[Document], dict[str, list[str]]], Document]
    network_operation: Callable[[Target], AbstractContextManager[None]]
    owned: Callable[..., Document]
    load_receipt: Callable[[Path, Document], Document]
    qualify: Callable[[Target, Delegation, Document, Document, str, Path], Document]

    def binding(self, target: Target, delegation: Delegation, owner: Document) -> Document:
        """Bind the receipt to the owner, source, delegation and asset pins."""
        return {
            **self.identity(target),
            "schema": SCHEMA,
            "ownerNonce": owner["nonce"],
            "incarnation": owner["incarnation"],
            "sourceArtifactDigest": self.source_digest(),
            "delegationDigest": delegation.digest,
            "assetSelectionDigest": digest(
                {
                    "manifests": self.assets.selection(),
                    "images": _inventory.selection(),
                }
            ),
        }

    def suspend(self, target: Target, delegation: Delegation, receipt: Document) -> Document:
        """Close submission and observe zero Pods before recording success."""
        phase = receipt["phase"]
        if phase not in {"running", "suspending", "suspended", "resuming", "restoring-admission"}:
            raise ValueError("Complete dormant Argo installation before suspending")
        live = self.inventory(target, delegation, receipt)
        self.terminal_workflows(target, delegation)
        pods = self.controller_pods(target, delegation, live)
        if phase in {"running", "resuming", "restoring-admission"}:
            before = {
                name: [pod["metadata"]["uid"] for pod in items] for name, items in pods.items()
            }
            if phase == "running":
                receipt["restoreReplicas"] = {
                    name: item["spec"]["replicas"] for name, item in live.items()
                }
            receipt.update(
                phase="suspending",
                history={"suspendStartedAtUnixNs": self.now(), "previousPods": before},
            )
            save_receipt(receipt_path(target), receipt)
        self.fence.set_closed(
            target,
            delegation,
            closed=True,
            expected_uid=receipt["fenceUID"],
            freeze_gitops=phase != "suspended",
        )
        if phase != "suspended":
            for name in reversed(list(_inventory.controller_names(delegation))):
                self.terminal_workflows(target, delegation)
                current = self.inventory(target, delegation, receipt)
                self.controller_pods(target, delegation, current)
                self.scale(target, current[name], 0)
        stopped = self.wait(target, delegation, receipt, dict.fromkeys(live, 0))
        self.terminal_workflows(target, delegation)
        if phase != "suspended":
            self.fence.set_closed(target, delegation, closed=True, expected_uid=receipt["fenceUID"])
        receipt["phase"] = "suspended"
        receipt["history"].setdefault("suspendCompletedAtUnixNs", self.now())
        save_receipt(receipt_path(target), receipt)
        return summary(target, receipt, stopped)

    def resume(self, target: Target, delegation: Delegation, receipt: Document) -> Document:
        """Restore the saved replica intent without adopting replacements."""
        phase = receipt["phase"]
        if phase not in {"suspended", "resuming", "restoring-admission", "running"}:
            raise ValueError("Complete installation or interrupted suspension before resuming")
        intent = receipt["restoreReplicas"]
        live = self.inventory(target, delegation, receipt)
        if set(intent) != set(live) or any(
            type(count) is not int or count not in (0, 1) for count in intent.values()
        ):
            raise ValueError("Argo recovery receipt does not identify the exact prior replicas")
        self.verify_governing_support(target, delegation, receipt)
        if phase == "running":
            return summary(target, receipt, self.wait(target, delegation, receipt, intent))
        self.fence.set_closed(
            target, delegation, closed=True, expected_uid=receipt["fenceUID"], freeze_gitops=True
        )
        applications = self.reviewed_applications(target, delegation)
        self.terminal_workflows(target, delegation)
        if phase != "restoring-admission":
            self.restore_controllers(target, delegation, receipt, live, applications)
        restored = self._verify_restoration(target, delegation, receipt)
        self.verify_governing_support(target, delegation, receipt)
        self.check_worker_fit(target)
        self.check_restore_preconditions(target, delegation, receipt["applicationDigest"])
        self.fence.set_closed(
            target,
            delegation,
            closed=not all(intent[name] for name in ("argo-server", "workflow-controller")),
            expected_uid=receipt["fenceUID"],
        )
        receipt["phase"] = "running"
        receipt["history"]["resumeCompletedAtUnixNs"] = self.now()
        save_receipt(receipt_path(target), receipt)
        return summary(target, receipt, restored)

    def _verify_restoration(
        self, target: Target, delegation: Delegation, receipt: Document
    ) -> Document:
        restored = self.wait(target, delegation, receipt, receipt["restoreReplicas"])
        current = self.inventory(target, delegation, receipt)
        pods = self.controller_pods(target, delegation, current)
        if observation(target, current, pods) != restored:
            raise ValueError("Argo Pods changed after the recorded restoration")
        if receipt["history"]["restoredInitializers"] != restored_initializers(
            target, pods, receipt["history"]["restoredPods"]
        ):
            raise ValueError("Installed Argo initializer evidence changed after restoration")
        if receipt["history"]["restoredPods"] != {
            name: item["pods"] for name, item in restored.items()
        }:
            raise ValueError("Argo Pods changed after the recorded restoration")
        return restored

    def check_restore_preconditions(
        self, target: Target, delegation: Delegation, applications: str
    ) -> None:
        if self.reviewed_applications(target, delegation) != applications:
            raise ValueError("Application desired state changed during fenced Argo restoration")
        self.terminal_workflows(target, delegation)

    def restore_controllers(
        self,
        target: Target,
        delegation: Delegation,
        receipt: Document,
        live: Document,
        applications: str,
    ) -> None:
        phase = receipt["phase"]
        nodes = self.runtime.node_identity(target)
        self.runtime.verify_nodes(nodes, profile=target.profile)
        worker = nodes[f"{target.name}-worker"]
        self.staged_images(
            target,
            [{**worker, "name": f"{target.name}-worker"}],
            {"worker": list(_inventory.required_images())},
        )
        if phase == "suspended":
            self.wait(target, delegation, receipt, dict.fromkeys(live, 0))
            receipt.update(
                phase="resuming",
                startupPending=None,
                startupCompleted=[],
                applicationDigest=applications,
            )
            receipt["history"]["resumeStartedAtUnixNs"] = self.now()
            save_receipt(receipt_path(target), receipt)
        self.check_restore_preconditions(target, delegation, receipt["applicationDigest"])
        self._start_in_order(target, delegation, receipt)
        self._record_restoration(target, delegation, receipt)

    def _start_in_order(self, target: Target, delegation: Delegation, receipt: Document) -> None:
        intent = receipt["restoreReplicas"]
        order = list(_inventory.controller_names(delegation))
        recorded = receipt["startupCompleted"]
        if recorded != order[: len(recorded)] or receipt["startupPending"] not in [
            None,
            *order[len(recorded) : len(recorded) + 1],
        ]:
            raise ValueError("Argo recovery receipt has an invalid startup checkpoint")
        completed = {name: intent[name] for name in recorded}
        if completed:
            self.wait(target, delegation, receipt, completed)
        for name in order[len(recorded) :]:
            live = self.inventory(target, delegation, receipt)
            check_replica_checkpoint(live, completed, receipt["startupPending"], intent)
            workload = live[name]
            if workload["spec"]["replicas"] < intent[name]:
                self.wait(target, delegation, receipt, {**completed, name: 0})
                self.check_restore_preconditions(target, delegation, receipt["applicationDigest"])
                self.check_worker_fit(target, self.admit_pod(target, workload))
                receipt["startupPending"] = name
                save_receipt(receipt_path(target), receipt)
                current = self.inventory(target, delegation, receipt)
                check_replica_checkpoint(current, completed, name, intent)
                if current[name]["spec"]["replicas"] != 0:
                    raise ValueError("Argo replica intent changed before the startup patch")
                self.scale(target, current[name], intent[name])
            completed[name] = intent[name]
            self.wait(target, delegation, receipt, completed)
            receipt["startupPending"] = None
            recorded.append(name)
            save_receipt(receipt_path(target), receipt)

    def _record_restoration(
        self, target: Target, delegation: Delegation, receipt: Document
    ) -> None:
        self.check_worker_fit(target)
        restored = self.wait(target, delegation, receipt, receipt["restoreReplicas"])
        current = self.inventory(target, delegation, receipt)
        pods = self.controller_pods(target, delegation, current)
        if observation(target, current, pods) != restored:
            raise ValueError("Argo Pods changed before recording restoration")
        restored_uids = {name: item["pods"] for name, item in restored.items()}
        receipt["history"].update(
            restoredPods=restored_uids,
            restoredInitializers=restored_initializers(target, pods, restored_uids),
        )
        receipt["phase"] = "restoring-admission"
        save_receipt(receipt_path(target), receipt)

    def prepare(self, target: Target, delegation: Delegation, receipt: Document) -> Document:
        """Create missing support and dormant controllers on explicit install."""
        if (
            receipt.get("phase") == "suspended"
            and "resumeStartedAtUnixNs" not in receipt["history"]
        ):
            self.verify_governing_support(target, delegation, receipt)
            return self.suspend(target, delegation, receipt)
        if receipt.get("phase") not in {None, "installing"}:
            raise ValueError("Argo already prepared; use an explicit lifecycle action")
        self.runtime.read_readiness(target)
        self.refuse_legacy_grants(target, delegation)
        namespaces = self.authority.namespaces_delegated(target, delegation)
        if "fenceUID" in receipt:
            self.verify_governing_support(target, delegation, receipt)
        elif receipt.get("consumerNamespaces", namespaces) != namespaces:
            raise ValueError("Consumer namespace UIDs differ from Argo lifecycle receipt")
        shared, documents = self.render(
            delegation, self.assets.download_assets(), minimal=True, networking=True
        )
        workloads = _inventory.controller_documents(delegation, documents)
        live = self.controller_workloads(target, delegation)
        if receipt.get("phase") is None:
            if live:
                raise ValueError("Argo workloads already exist; refusing to adopt an installation")
            receipt.update(
                phase="installing",
                installation=str(uuid4()),
                controllers={},
                consumerNamespaces=namespaces,
                restoreReplicas={
                    item["metadata"]["name"]: item["spec"]["replicas"] for item in workloads
                },
                history={},
            )
            save_receipt(receipt_path(target), receipt)
        dormant = _dormant(workloads, receipt, live)
        support = [item for item in documents if item["kind"] not in {"Deployment", "StatefulSet"}]
        self._install_support(target, shared, support)
        self._bind_fence(target, delegation, receipt, support)
        return self._install_controllers(target, delegation, receipt, dormant, live)

    def _install_support(
        self, target: Target, shared: list[Document], support: list[Document]
    ) -> None:
        found = self.authority.inventory(target, shared, support, complete=False)
        for item in support:
            if (actual := found.get(reference(item))) is not None:
                check_installed_document(item, actual)

        for item in shared:
            self.create_missing(target, [item], found)
            if item["kind"] == "CustomResourceDefinition":
                self.kube(
                    target,
                    [
                        "wait",
                        "--for=condition=Established",
                        f"crd/{item['metadata']['name']}",
                        "--timeout=30s",
                    ],
                )
        early = (
            "Namespace",
            "ConfigMap",
            "ValidatingAdmissionPolicy",
            "ValidatingAdmissionPolicyBinding",
        )
        for kind in early:
            self.create_missing(target, [item for item in support if item["kind"] == kind], found)
        self.authority.verify_admission(target, support)
        self.create_missing(target, [item for item in support if item["kind"] not in early], found)

    def _bind_fence(
        self,
        target: Target,
        delegation: Delegation,
        receipt: Document,
        support: list[Document],
    ) -> None:
        fence_uid = self.fence.read_fence(target, delegation)["metadata"]["uid"]
        if receipt.get("fenceUID", fence_uid) != fence_uid:
            raise ValueError("Argo Workflow fence identity changed during dormant installation")
        anchors = self.governing_anchors(target, support)
        if receipt.get("governingSupport", anchors) != anchors:
            raise ValueError("Argo governing support changed during dormant installation")
        receipt.update(fenceUID=fence_uid, governingSupport=anchors)
        save_receipt(receipt_path(target), receipt)
        self.fence.set_closed(target, delegation, closed=True, expected_uid=fence_uid)

    def _install_controllers(
        self,
        target: Target,
        delegation: Delegation,
        receipt: Document,
        dormant: list[Document],
        live: Document,
    ) -> Document:
        for item in dormant:
            name = item["metadata"]["name"]
            if name not in live:
                self.kube(target, ["create", "-f", "-"], [item])
            current = self.controller_workloads(target, delegation)[name]
            record = check_dormant_workload(item, current, receipt["controllers"].get(name))
            receipt["controllers"][name] = record
            save_receipt(receipt_path(target), receipt)
        stopped = self.wait(target, delegation, receipt, dict.fromkeys(receipt["controllers"], 0))
        receipt["phase"] = "suspended"
        receipt["history"]["installedDormantAtUnixNs"] = self.now()
        save_receipt(receipt_path(target), receipt)
        return summary(target, receipt, stopped)

    def status(self, target: Target, delegation: Delegation, receipt: Document) -> Document:
        if receipt["phase"] == "installing":
            found = self.controller_workloads(target, delegation)
            expected = _inventory.controller_names(delegation)
            if any(
                name not in expected
                or (item["kind"], item["metadata"]["namespace"]) != expected[name]
                or item["metadata"].get("annotations", {}).get(INSTALLATION)
                != receipt["installation"]
                or not contains(labels(delegation), item["metadata"].get("labels"))
                or (
                    name in receipt["controllers"]
                    and item["metadata"]["uid"] != receipt["controllers"][name]["uid"]
                )
                for name, item in found.items()
            ):
                raise ValueError("Partial dormant Argo installation differs from the receipt")
        else:
            found = self.inventory(target, delegation, receipt)
        evidence = summary(
            target,
            receipt,
            observation(target, found, self.controller_pods(target, delegation, found)),
        )
        if "fenceUID" in receipt:
            fence = self.fence.read_fence(target, delegation)
            if fence["metadata"]["uid"] != receipt["fenceUID"]:
                raise ValueError("Argo Workflow fence identity changed")
            evidence["workflowAdmission"] = fence["data"]["mode"]
        return evidence

    def operate(  # noqa: PLR0913  Preserve the measured child and direct lifecycle signatures.
        self,
        target: Target,
        delegation: Delegation,
        action: str,
        timeout: int,
        *,
        request: Document | None = None,
        host_id: str | None = None,
        peak_receipt: Path | None = None,
    ) -> Document:
        """Run one action under the target lock and deadline.

        Reject source or owner drift before cluster access. Preserve the
        last private checkpoint on failure for an explicit retry.
        """
        if target.profile != MINIMAL_PROFILE or target.consumer != delegation.consumer:
            raise ValueError("Exact minimal-demo consumer target required")
        with isolated.deadline(timeout), self.network_operation(target):
            owner = self.owned(target, require_ready=False)
            if owner["phase"] != "provisioned":
                raise ValueError("Expected provisioned minimal-demo ownership")
            expected = self.binding(target, delegation, owner)
            path = receipt_path(target)
            receipt = (
                self.load_receipt(path, expected)
                if action != "install" or os.path.lexists(path)
                else expected
            )
            if action == "install":
                return self.prepare(target, delegation, receipt)
            if action == "suspend":
                return self.suspend(target, delegation, receipt)
            if action == "resume":
                return self.resume(target, delegation, receipt)
            if action == "qualify":
                if request is None or host_id is None or peak_receipt is None:
                    raise ValueError(
                        "Qualification requires the original request, host ID and private peak receipt"
                    )
                return self.qualify(target, delegation, receipt, request, host_id, peak_receipt)
            return self.status(target, delegation, receipt)


def _dormant(workloads: list[Document], receipt: Document, live: Document) -> list[Document]:
    dormant = []
    for reviewed in workloads:
        item = deepcopy(reviewed)
        item["spec"]["replicas"] = 0
        item["metadata"].setdefault("annotations", {})[INSTALLATION] = receipt["installation"]
        dormant.append(item)
    names = {item["metadata"]["name"] for item in dormant}
    if not set(live) <= names:
        raise ValueError("Unexpected Argo workload in a controller namespace")
    for item in dormant:
        name = item["metadata"]["name"]
        if name in live:
            check_dormant_workload(item, live[name], receipt["controllers"].get(name))
        elif name in receipt["controllers"]:
            raise ValueError("Recorded Argo workload is missing; refusing replacement")
    return dormant
