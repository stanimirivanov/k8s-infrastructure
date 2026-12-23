"""Apply or explicitly recover a bounded foundation transition."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..capacity import Repair, policy  # noqa: TID252  Use the selected archive.
from ..isolated import OwnerFiles, Runtime, Target  # noqa: TID252  Use the selected archive.
from ._files import NodeFiles
from ._journal import Journal
from ._review import (
    FORMAT,
    ROLES,
    TRANSITION_TEST_PROFILE,
    Document,
    Review,
    digest,
    encoded,
    machine,
)

verify_allocatable = policy.verify_allocatable
AllocatableMismatch = policy.AllocatableMismatch
# The disposable drill can stop after an effect completes and before
# the matching journal intention advances.
AfterEffect = Callable[[str, str | None], None]


def node_ready(role: str, node: Document) -> bool:
    """Require a schedulable node with only the expected control-plane taint."""
    conditions = {entry["type"]: entry["status"] for entry in node["status"]["conditions"]}
    spec = node.get("spec", {})

    def allowed(taint: Document) -> bool:
        return (
            role == "control-plane"
            and taint.get("key") == "node-role.kubernetes.io/control-plane"
            and taint.get("effect") == "NoSchedule"
        )

    return (
        conditions.get("Ready") == "True"
        and conditions.get("NetworkUnavailable", "False") == "False"
        and not spec.get("unschedulable", False)
        and not any(
            t.get("effect") in {"NoSchedule", "NoExecute"} and not allowed(t)
            for t in spec.get("taints", [])
        )
    )


def check_caps(node: Document, budget: Document) -> bool:
    """Check all four enforced Docker limits."""
    return (
        node.get("cpu") == budget["cpus"] * 10**9
        and node.get("memory") == budget["memoryBytes"]
        and node.get("pids") == 2048
        and node.get("swap") == budget["memoryBytes"]
    )


def _controller_ready(item: Document) -> bool:
    spec, status, meta = item.get("spec", {}), item.get("status", {}), item["metadata"]
    if item["kind"] == "DaemonSet":
        desired, observed = status.get("desiredNumberScheduled", 0), status.get("numberReady", 0)
    elif item["kind"] == "Deployment":
        desired, observed = spec.get("replicas", 1), status.get("readyReplicas", 0)
    else:
        return True
    return bool(
        desired > 0
        and observed == desired
        and status.get("observedGeneration", -1) >= meta.get("generation", 0)
    )


@dataclass
class Transition:
    """Bind the retained journal, node files and native operations to one checkout."""

    store: Journal
    private: NodeFiles

    def __post_init__(self) -> None:
        if self.review.profiles is not self.capacity.lifecycle.profiles:
            raise ValueError("Transition requires one reviewed profile source")

    @property
    def capacity(self) -> Repair:
        """Use the same runtime for private and public observations."""
        return self.private.capacity

    @property
    def runtime(self) -> Runtime:
        """Use the verified native boundary of the capacity adapter."""
        return self.capacity.lifecycle.runtime

    @property
    def review(self) -> Review:
        """Use the same profile rules as the journal."""
        return self.store.review

    node_ready = staticmethod(node_ready)
    check_caps = staticmethod(check_caps)

    def successor_owner(self, target: Target, journal: Document) -> bytes:
        """Encode the successor owner while preserving predecessor data."""
        return encoded(self.store.successor_owner(target, journal))

    def foundation(self, target: Target) -> tuple[list[list[Any]], bool]:
        """Verify a quiesced foundation and reject persistent volumes.

        Pod identities can change on kubelet restart. Controller UIDs
        and generations must remain fixed.
        """
        documents = json.loads(
            self.runtime.kubectl(
                target,
                [
                    "get",
                    "namespaces,deployments,statefulsets,daemonsets,jobs,cronjobs,persistentvolumes,persistentvolumeclaims",
                    "-A",
                    "-o",
                    "json",
                ],
            )
        )
        result = []
        ready = True
        for item in documents["items"]:
            kind, meta = item["kind"], item["metadata"]
            if kind in {
                "PersistentVolume",
                "PersistentVolumeClaim",
                "StatefulSet",
                "Job",
                "CronJob",
            }:
                raise ValueError(
                    "Initial retained transition refuses persistent volumes/claims or workload controllers"
                )
            if not meta.get("uid") or meta.get("deletionTimestamp"):
                raise ValueError("Foundation resource identity is missing or deleting")
            result.append(
                [
                    kind,
                    meta.get("namespace", ""),
                    meta["name"],
                    meta["uid"],
                    meta.get("generation", 0),
                ]
            )
            ready = ready and _controller_ready(item)
        keys = {tuple(entry[:3]) for entry in result}
        required = {
            ("Namespace", "", "kube-system"),
            ("Deployment", "kube-system", "coredns"),
            ("DaemonSet", "kube-system", "cilium"),
            ("DaemonSet", "kube-system", "cilium-envoy"),
            ("Deployment", "kube-system", "cilium-operator"),
            ("Deployment", "local-path-storage", "local-path-provisioner"),
        }
        if not required <= keys:
            raise ValueError("Required network/DNS/storage foundation resources are absent")
        return sorted(result), ready

    def bind(
        self, target: Target, request: Document, journal: Document | None = None
    ) -> tuple[bytes, Document, Document]:
        """Verify the exact reviewed identities for transition recovery."""
        successor = self.review.request_successor(target, request)
        current = self.store.read(target.path("owner.json"), OwnerFiles.maximum)
        record = self._owner(target, current, journal)
        self.runtime.prerequisites(successor, creating=True)
        source = self.capacity.lifecycle.source_identity(target)
        if (
            source.get("providerRevision") != request["providerRevision"]
            or source.get("providerDirty") is not False
        ):
            raise ValueError("Transition requires the exact reviewed clean provider Git revision")
        if (
            self.runtime.engine(target) != record["endpoint"]
            or target.name not in self.runtime.clusters(target)
            or self.runtime.incarnation(target) != request["incarnation"]
            or record["incarnation"] != request["incarnation"]
        ):
            raise ValueError("Retained endpoint or cluster incarnation changed")
        self.runtime.verify_context(target)
        containers = self.runtime.node_identity(target)
        nodes = self.capacity.observations(target)
        for role in ROLES:
            evidence = request["nodes"][role]
            name = f"{target.name}-{role}"
            observed_capacity = nodes[role]["status"]["capacity"]
            if not isinstance(observed_capacity, dict):
                raise ValueError("Node capacity must be a resource map")
            # Project live Kubernetes CPU and memory. The reviewed
            # request still passes the exact-key machine validator.
            observed_machine = machine(
                {key: observed_capacity.get(key) for key in ("cpu", "memory")}
            )
            if (
                record["nodeIds"].get(name) != evidence["containerId"]
                or containers[name]["id"] != evidence["containerId"]
                or nodes[role]["metadata"]["uid"] != evidence["uid"]
                or observed_machine != machine(evidence["newMachineCapacity"])
            ):
                raise ValueError("Original node identity or stable engine capacity changed")
        self.capacity.preflight_workloads(successor)
        snapshot, _ = self.foundation(target)
        if journal is not None and snapshot != journal["foundation"]:
            raise ValueError("Foundation identity/configuration changed during transition")
        return current, containers, nodes

    def preflight(self, target: Target, request: Document) -> Document:
        """Verify both configs and paths before reserving a journal."""
        current, containers, nodes = self.bind(target, request)
        self.runtime.verify_nodes(containers, profile=target.profile)
        for role in ROLES:
            if not check_caps(
                containers[f"{target.name}-{role}"],
                self.review.profiles.load_profile(name=target.profile)["nodes"][role],
            ):
                raise ValueError("Predecessor caps or no-swap policy differ")
            if not node_ready(role, nodes[role]):
                raise ValueError("Predecessor nodes must be Ready and uncordoned before transition")
        snapshot, ready = self.foundation(target)
        if not ready:
            raise ValueError("Foundation controllers are not ready for transition")
        hashes = {}
        repair_hashes = {}
        for role in ROLES:
            node = request["nodes"][role]
            observed, config = self.capacity.read_configuration(target, node["containerId"])
            if observed != node["oldConfigSha256"]:
                raise ValueError("Predecessor config hash differs from reviewed request")
            desired = self.review.desired_configuration(
                config,
                node,
                role,
                successor_profile=self.review.request_successor(target, request).profile,
            )
            self.private.execute(
                target,
                node["containerId"],
                self.private.PREFLIGHT,
                request["operationId"],
                observed,
            )
            hashes[role] = digest(encoded(desired))
            repair_hashes[role] = self.private.repair_hash(
                target, node["containerId"], request["operationId"]
            )
        # Observe again before reservation to catch changes after preview.
        repeated, repeated_containers, _ = self.bind(target, request)
        if (
            current != repeated
            or containers != repeated_containers
            or self.foundation(target)[0] != snapshot
        ):
            raise ValueError("Preflight identity changed before journal reservation")
        return {
            "format": FORMAT,
            "request": request,
            "requestHash": digest(encoded(request)),
            "phase": "prepared",
            "stages": {r: "pending" for r in ROLES},
            "predecessorOwner": current.decode(),
            "predecessorOwnerHash": digest(current),
            "kindHash": digest(self.store.read(target.path("kind.yaml"))),
            "kubeconfigHash": digest(self.store.read(target.path("kubeconfig"))),
            "foundation": snapshot,
            "desiredHashes": hashes,
            "repairBackupHashes": repair_hashes,
        }

    def guarded(self, target: Target, journal: Document) -> Document:
        """Verify the caps and hashes allowed for the recorded phase."""
        _, containers, nodes = self.bind(target, journal["request"], journal)
        successor = self.review.request_successor(target, journal["request"])
        previous = self.review.profiles.load_profile(name=target.profile)["nodes"]
        desired = self.review.profiles.load_profile(name=successor.profile)["nodes"]
        for role, stage in journal["stages"].items():
            actual = containers[f"{target.name}-{role}"]
            before, after = previous[role], desired[role]
            permitted = (
                [before]
                if stage == "pending"
                else [before, after]
                if stage == "cap-intent"
                else [after]
            )
            if not any(check_caps(actual, budget) for budget in permitted):
                raise ValueError("Node caps differ from the recorded transition phase")
            if stage == "verified":
                verify_allocatable(nodes[role]["status"], after)
                if not node_ready(role, nodes[role]):
                    raise ValueError("Previously verified node is no longer Ready/schedulable")
            self.private.verify(target, journal, role)
        return containers

    def wait_node(self, target: Target, journal: Document, role: str) -> None:
        """Bound readiness retries to observations that can converge."""
        deadline = time.monotonic() + 120
        budget = self.review.profiles.load_profile(
            name=self.review.request_successor(target, journal["request"]).profile
        )["nodes"][role]
        while True:
            _, _, nodes = self.bind(target, journal["request"], journal)
            node = nodes[role]

            try:
                verify_allocatable(node["status"], budget)
                if node_ready(role, node) and self.foundation(target)[1]:
                    return
            except AllocatableMismatch:
                pass
            if time.monotonic() >= deadline:
                raise ValueError("Transition node readiness did not converge; retain state")
            time.sleep(2)

    def advance(
        self,
        target: Target,
        journal: Document,
        *,
        recovery: bool,
        after_effect: AfterEffect | None = None,
    ) -> None:
        """Resume durable intentions in order, preserving successful effects."""
        operation = journal["request"]["operationId"]
        if journal["phase"] in {"prepared", "backups"}:
            self.guarded(target, journal)
            journal["phase"] = "backups"
            self.store.save(target, journal)
            for role in ROLES:
                node = journal["request"]["nodes"][role]
                self.private.execute(
                    target,
                    node["containerId"],
                    self.private.BACKUP,
                    operation,
                    node["oldConfigSha256"],
                    "recover" if recovery else "apply",
                )
            journal["phase"] = "nodes"
            self.store.save(target, journal)
        for role in ROLES:
            self._advance_node(target, journal, role, recovery=recovery, after_effect=after_effect)

    def _advance_node(
        self,
        target: Target,
        journal: Document,
        role: str,
        *,
        recovery: bool,
        after_effect: AfterEffect | None,
    ) -> None:
        operation = journal["request"]["operationId"]
        node = journal["request"]["nodes"][role]
        self.guarded(target, journal)
        if journal["stages"][role] == "verified":
            return
        original = self.private.backup_configuration(
            target, node["containerId"], operation, node["oldConfigSha256"]
        )
        desired = self.review.desired_configuration(
            original,
            node,
            role,
            successor_profile=self.review.request_successor(target, journal["request"]).profile,
        )
        if digest(encoded(desired)) != journal["desiredHashes"][role]:
            raise ValueError("Recorded desired policy changed")
        if journal["stages"][role] == "pending":
            if not self.foundation(target)[1]:
                raise ValueError("Foundation is not ready to advance to another node")
            self.store.stage(target, journal, role, "cap-intent")
        if journal["stages"][role] == "cap-intent":
            self._enlarge(target, journal, role, after_effect)
            self.store.stage(target, journal, role, "write-intent")
        if journal["stages"][role] == "write-intent":
            self.guarded(target, journal)
            self.private.write(target, node, operation, desired, recovery=recovery)
            if after_effect is not None:
                after_effect("write", role)
            self.store.stage(target, journal, role, "restart-intent")
        if journal["stages"][role] == "restart-intent":
            self.guarded(target, journal)
            self.runtime.restart_kubelet(target, node["containerId"])
            if after_effect is not None:
                after_effect("restart", role)
            self.wait_node(target, journal, role)
            self.store.stage(target, journal, role, "verified")

    def finalize(
        self,
        target: Target,
        journal: Document,
        *,
        recovery: bool,
        after_effect: AfterEffect | None = None,
    ) -> Document:
        """Publish ownership only after both nodes and the foundation converge."""
        successor = self.review.request_successor(target, journal["request"])
        self.guarded(target, journal)
        self.runtime.verify_nodes(self.runtime.node_identity(target), profile=successor.profile)
        self.runtime.read_readiness(successor, wait=True)
        if not self.foundation(target)[1]:
            raise ValueError("Foundation is not ready for ownership finalization")
        if journal["phase"] != "complete":
            journal["phase"] = "finalizing"
            self.store.save(target, journal)
            current, _, _ = self.bind(target, journal["request"], journal)
            desired = self.successor_owner(target, journal)
            if digest(current) == journal["predecessorOwnerHash"]:
                self.store.replace(
                    target.path("owner.json"), desired, journal["predecessorOwnerHash"]
                )
                if after_effect is not None:
                    after_effect("owner-commit", None)
            elif current != desired or not recovery:
                raise ValueError("Ownership finalization requires explicit recorded recovery")
            self.bind(target, journal["request"], journal)
            journal["phase"] = "complete"
            self.store.save(target, journal)
        return {
            "execution": "performed",
            "cluster": target.name,
            "operationId": journal["request"]["operationId"],
            "requestHash": journal["requestHash"],
            "profile": successor.profile,
            "profileDigest": self.review.profiles.identity(successor)["profileDigest"],
            "incarnation": journal["request"]["incarnation"],
            "journalReference": str(target.path("transition.json")),
            "originalRepairBackupsRetained": True,
            "kindAndKubeconfigBytesPreserved": True,
            "liveFullInstallationQualification": "pending",
            **(
                {
                    "qualificationScope": "disposable memory-transition protocol only; CPU growth and full installation unqualified"
                }
                if successor.profile == TRANSITION_TEST_PROFILE
                else {}
            ),
        }

    def execute(
        self,
        target: Target,
        request: Document,
        action: str,
        *,
        after_effect: AfterEffect | None = None,
    ) -> Document:
        """Inspect, apply or recover the exact reviewed transition."""
        if after_effect is not None and (
            not target.consumer.startswith("qual-")
            or action != "apply"
            or not callable(after_effect)
        ):
            raise ValueError("Effect checkpoints are limited to explicit disposable apply drills")
        request = self.review.validate_request(target, request)
        if action == "inspect":
            return self._inspect(target, request)
        if action not in {"apply", "recover"}:
            raise ValueError("Unknown transition operation")
        if action == "apply" and not self.store.exists(target.path("transition.json")):
            # Refuse invalid evidence before creating the durable lock. Bind again under lock.
            self.capacity.lifecycle.state.load(target)
        with (
            target.mutation(),
            self.store.locked(target, create=action == "apply", fresh=after_effect is not None),
        ):
            if action == "apply":
                if self.store.exists(target.path("transition.json")):
                    raise ValueError("Existing transition journal; inspect and explicitly recover")
                journal = self.preflight(target, request)
                self.store.exclusive(target.path("transition.json"), encoded(journal))
            else:
                journal = self.store.load(target, request)
            if journal["phase"] not in {"finalizing", "complete"}:
                self.advance(
                    target, journal, recovery=action == "recover", after_effect=after_effect
                )
            return self.finalize(
                target, journal, recovery=action == "recover", after_effect=after_effect
            )

    def _owner(self, target: Target, current: bytes, journal: Document | None) -> Document:
        result = OwnerFiles.decode(current)
        if journal is None:
            record = self.capacity.lifecycle.state.load(target)
            if result != record or record["phase"] != "ready":
                raise ValueError("Transition requires the retained ready predecessor owner")
            return record
        allowed = set()
        if journal["phase"] != "complete":
            allowed.add(journal["predecessorOwner"].encode())
        if journal["phase"] in {"finalizing", "complete"}:
            allowed.add(self.successor_owner(target, journal))
        if current not in allowed:
            raise ValueError("Ownership changed outside the recorded transition boundary")
        if (
            digest(self.store.read(target.path("kind.yaml"))) != journal["kindHash"]
            or digest(self.store.read(target.path("kubeconfig"))) != journal["kubeconfigHash"]
        ):
            raise ValueError("Retained configuration/access bytes changed")
        return result

    def _enlarge(
        self, target: Target, journal: Document, role: str, after_effect: AfterEffect | None
    ) -> None:
        node = journal["request"]["nodes"][role]
        containers = self.guarded(target, journal)
        budget = self.review.profiles.load_profile(
            name=self.review.request_successor(target, journal["request"]).profile
        )["nodes"][role]
        if not check_caps(containers[f"{target.name}-{role}"], budget):
            self.runtime.update_limits(target, node["containerId"], budget)
            if after_effect is not None:
                after_effect("cap", role)
        # Verify the actual cap before recording write intent.
        actual = self.runtime.node_identity(target)[f"{target.name}-{role}"]
        if not check_caps(actual, budget) or actual["id"] != node["containerId"]:
            raise ValueError("Enlarged node budget was not observed")

    def _inspect(self, target: Target, request: Document) -> Document:
        if self.store.exists(target.path("transition.json")):
            with self.store.locked(target, create=False):
                journal = self.store.load(target, request)
                self.guarded(target, journal)
                return {
                    "execution": "read-only",
                    "cluster": target.name,
                    "requestHash": journal["requestHash"],
                    "phase": journal["phase"],
                    "stages": journal["stages"],
                    "reviewRequired": "Explicit recovery scope; no retry performed",
                }
        journal = self.preflight(target, request)
        return {
            "execution": "read-only",
            "cluster": target.name,
            "requestHash": journal["requestHash"],
            "desiredHashes": journal["desiredHashes"],
            "repairBackupHashes": journal["repairBackupHashes"],
            "readyForApproval": True,
            "liveQualification": "pending",
        }
