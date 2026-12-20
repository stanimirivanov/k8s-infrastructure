"""Explicit, ownership-checked allocatable reconciliation for isolated kind nodes."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from dataclasses import dataclass
from functools import partial
from typing import Any, ClassVar

import yaml

from .. import Kubectl  # noqa: TID252  Bind the reviewed runner.
from ..isolated import Lifecycle, Target, compat  # noqa: TID252  Use the selected archive.
from ._foundation import foundation_pods
from ._policy import (
    POLICY,
    AllocatableMismatch,
    envelope,
    kubelet_configuration,
    pod_requests,
    verify_allocatable,
)

# Fixed provider-owned paths; never interpolate target names or configuration into
# shell text. The only positional input is a validated SHA-256, checked again
# immediately before replacement. Backups stay inside the original owned node.
# Keep each precondition standalone: errexit ignores non-final failures in && lists.
READ = """set -eu
p=/var/lib/kubelet/config.yaml
test ! -L /var/lib/kubelet
test ! -L "$p"
test -f "$p"
test "$(stat -c %s "$p")" -le 65536
sha256sum "$p"
base64 --wrap=0 "$p"
"""
WRITE = """set -eu
p=/var/lib/kubelet/config.yaml
b=/var/lib/kubelet/config.before-allocatable.yaml
n=/var/lib/kubelet/config.allocatable-next
umask 077
set -C
test ! -L /var/lib/kubelet
test ! -L "$p"
test -f "$p"
test "$(sha256sum "$p" | cut -d ' ' -f 1)" = "$1"
test ! -e "$b"
test ! -L "$b"
test ! -e "$n"
test ! -L "$n"
cat "$p" > "$b"
cat > "$n"
chmod 600 "$n"
test "$(sha256sum "$p" | cut -d ' ' -f 1)" = "$1"
mv -T -- "$n" "$p"
"""


type Document = dict[str, Any]


@dataclass(frozen=True)
class _Plan:
    role: str
    uid: str
    node_id: str
    digest: str
    current: Document
    desired: Document
    converged: bool


@dataclass
class Repair:
    """Bind capacity checks and explicit repair to one isolated lifecycle."""

    lifecycle: Lifecycle
    READ: ClassVar[str] = READ
    WRITE: ClassVar[str] = WRITE

    def budgets(self, target: Target) -> dict[str, Document]:
        """Read the selected profile from this lifecycle's checkout."""
        nodes: dict[str, Document] = self.lifecycle.profiles.load_profile(name=target.profile)[
            "nodes"
        ]
        return nodes

    def client(self, target: Target) -> Kubectl:
        """Bind fixture operations to the same context and bounded command."""
        return Kubectl(
            target.path("kubeconfig"),
            target.context,
            partial(self.lifecycle.runtime.command, target),
        )

    def measure(self, target: Target, *, uids: dict[str, str] | None = None) -> Document:
        """Check exact allocatable without invoking reconciliation."""
        nodes = self.observations(target)
        if (
            uids is not None
            and {role: node["metadata"]["uid"] for role, node in nodes.items()} != uids
        ):
            raise ValueError("Capacity qualification node UID changed")
        budgets = self.budgets(target)
        return {
            role: verify_allocatable(node["status"], budgets[role]) for role, node in nodes.items()
        }

    def preview(self, target: Target, action: str = "apply") -> Document:
        """Pure preview: no command, state-file read or target mutation."""
        return {
            "action": action,
            "cluster": target.name,
            "context": target.context,
            "dockerContext": target.docker_context,
            "capacityPolicy": POLICY,
            "podEnvelopes": self.lifecycle.profiles.scheduler_envelopes(target),
            "rawCapacity": "host-derived; not rewritten or usable as a workload budget",
            "effects": "Require a foundation-only target and quiesced workload scheduling/configuration; verify original ownership; preflight both configs; atomically replace changed kubelet configs, retain originals, restart only nodes needing reconciliation; verify allocatable",
            "exclusions": [
                "Docker resize",
                "cluster replacement",
                "profile/owner migration",
                "consumer workloads",
            ],
            "execution": "not-performed",
        }

    def observations(self, target: Target) -> dict[str, Document]:
        """Read only the exact two nodes and reject pressure, placement or UID gaps."""
        data = json.loads(
            self.lifecycle.runtime.kubectl(
                target, ["--request-timeout=30s", "get", "nodes", "-o", "json"]
            )
        )
        roles = self.budgets(target)
        expected = {f"{target.name}-{role}": role for role in roles}
        items = data.get("items", [])
        if len(items) != 2 or {n.get("metadata", {}).get("name") for n in items} != set(expected):
            raise ValueError("Unexpected capacity target topology")
        result = {}
        for item in items:
            meta = item["metadata"]
            role = expected[meta["name"]]
            labels = meta.get("labels", {})
            conditions = {
                c["type"]: c["status"] for c in item.get("status", {}).get("conditions", [])
            }
            if (
                not meta.get("uid")
                or labels.get("kubernetes.io/os") != "linux"
                or labels.get("kubernetes.io/arch") != "amd64"
                or item.get("status", {}).get("nodeInfo", {}).get("kubeletVersion") != "v1.35.0"
                or labels.get(compat.LABEL) != target.consumer
                or labels.get("k8s-infrastructure.io/role") != role
                or any(
                    conditions.get(k) != "False"
                    for k in ("MemoryPressure", "DiskPressure", "PIDPressure")
                )
            ):
                raise ValueError("Capacity target identity or pressure is unsuitable")
            result[role] = item
        return result

    def read_configuration(self, target: Target, node_id: str) -> tuple[str, Document]:
        """Read bounded kubelet YAML and verify its reported SHA-256."""
        raw = self.lifecycle.runtime.command(
            target,
            ["docker", "--context", target.docker_context, "exec", node_id, "sh", "-ceu", READ],
        )
        digest_line, separator, body = raw.partition("\n")
        digest = digest_line.split()[0] if digest_line.split() else ""
        if not separator or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("Cannot bind original kubelet configuration")
        content = base64.b64decode(body, validate=True)
        if len(content) > 65536 or hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("Kubelet config changed during bounded preflight read")
        config = yaml.safe_load(content.decode("utf8"))
        if not isinstance(config, dict):
            raise ValueError("Unexpected kubelet configuration")
        return digest, config

    def wait_allocatable(self, target: Target) -> dict[str, Any]:
        """A finite observation wait; API/identity errors fail immediately."""
        deadline = time.monotonic() + 120
        while True:
            try:
                return self.measure(target)
            except AllocatableMismatch:
                if time.monotonic() >= deadline:
                    raise ValueError(
                        "Kubelet allocatable did not converge; retain configs and inspect target"
                    ) from None
                time.sleep(2)

    def preflight_workloads(self, target: Target) -> None:
        """Refuse repair after consumer/controller activation or above the new envelope.

        This first repair capability is intentionally foundation-only. Operators must
        quiesce scheduling/config changes for the approved window; observations are
        not an atomic admission lock. Never evict applications as a side effect.
        """
        active = foundation_pods(partial(self.lifecycle.runtime.kubectl, target))
        for role, budget in self.budgets(target).items():
            limits = envelope(budget)
            selected = [
                p
                for p in active
                if p.get("spec", {}).get("nodeName") in (None, "", f"{target.name}-{role}")
            ]
            requests = [pod_requests(p) for p in selected]
            if (
                sum(r["cpu"] for r in requests) > limits["cpuMillicores"]
                or sum(r["memory"] for r in requests) > limits["memoryBytes"]
            ):
                raise ValueError(
                    "Existing or pending Pod requests exceed the corrected scheduler envelope"
                )
        # CNPG's Cluster is an operator-managed desired state, not a StatefulSet.
        # Refuse it even before its first Pod exists. Missing CRD is a known absence;
        # a discovery/authorization failure must never be interpreted as absence.
        api = self.lifecycle.runtime.kubectl(
            target,
            [
                "--request-timeout=30s",
                "get",
                "crd",
                "clusters.postgresql.cnpg.io",
                "--ignore-not-found",
                "-o",
                "name",
            ],
        )
        if api.strip():
            clusters = json.loads(
                self.lifecycle.runtime.kubectl(
                    target,
                    [
                        "--request-timeout=30s",
                        "get",
                        "clusters.postgresql.cnpg.io",
                        "-A",
                        "-o",
                        "json",
                    ],
                )
            )
            if clusters.get("items"):
                raise ValueError(
                    "Consumer database desired state present; foundation-only repair refused"
                )

    def verify_owner(self, target: Target) -> Document:
        """Require an owned target in a phase that permits repair."""
        record = self.lifecycle.owned(target, require_ready=False)
        if record.get("phase") not in {"ready", "provisioned", "partial"}:
            raise ValueError("Capacity repair refuses creation reservation or deleting state")
        return record

    def configure(self, target: Target) -> Document:
        """Repair an owned target, including before CNI readiness.

        Preflight both nodes before writing. Stop on a partial write or
        restart failure and preserve current configs, backups, ownership,
        and Docker budgets. A retry skips a healthy unchanged node and can
        restart a node whose new config is already written. Refuse foreign
        reservations.
        """
        original_owner = self.verify_owner(target)
        plans = self._plans(target, original_owner)
        changed = []
        for plan in plans:
            if plan.current == plan.desired and plan.converged:
                continue
            self._apply(target, original_owner, plan)
            changed.append(plan.role)
        result = self.wait_allocatable(target)
        self._same_owner(target, original_owner)
        self.lifecycle.runtime.verify_nodes(
            self.lifecycle.runtime.node_identity(target), profile=target.profile
        )
        final = self.observations(target)
        if any(final[plan.role]["metadata"]["uid"] != plan.uid for plan in plans):
            raise ValueError("Node UID changed while waiting for allocatable")
        if original_owner["phase"] == "ready":
            self.lifecycle.health(target)
        return {
            "cluster": target.name,
            "incarnation": self.lifecycle.runtime.incarnation(target),
            "capacityPolicy": POLICY,
            "restartedNodes": changed,
            "nodes": result,
            "backupReference": "/var/lib/kubelet/config.before-allocatable.yaml on changed owned nodes",
            "dockerBudgetsChanged": False,
            "execution": "performed",
        }

    def _same_owner(self, target: Target, owner: Document) -> None:
        if self.verify_owner(target) != owner:
            raise ValueError("Capacity repair owner changed")

    def _plans(self, target: Target, owner: Document) -> list[_Plan]:
        containers = self.lifecycle.runtime.node_identity(target)
        if {name: node["id"] for name, node in containers.items()} != owner["nodeIds"]:
            raise ValueError("Invalid owned node container identity")
        self.lifecycle.runtime.verify_nodes(containers, profile=target.profile)
        nodes = self.observations(target)
        self.preflight_workloads(target)
        budgets = self.budgets(target)
        plans = []
        for role, node in nodes.items():
            container = containers[node["metadata"]["name"]]
            node_id = container["id"]
            if not re.fullmatch("[a-f0-9]{64}", node_id):
                raise ValueError("Invalid owned node container identity")
            digest, current = self.read_configuration(target, node_id)
            desired = kubelet_configuration(
                current, node["status"].get("capacity", {}), budgets[role]
            )
            if len((json.dumps(desired) + "\n").encode()) > 65536:
                raise ValueError("Corrected kubelet configuration exceeds bounded file size")
            try:
                verify_allocatable(node["status"], budgets[role])
                converged = True
            except AllocatableMismatch:
                converged = False
            plans.append(
                _Plan(role, node["metadata"]["uid"], node_id, digest, current, desired, converged)
            )
        return plans

    def _apply(self, target: Target, owner: Document, plan: _Plan) -> None:
        self._same_owner(target, owner)
        self.preflight_workloads(target)
        if self.observations(target)[plan.role]["metadata"]["uid"] != plan.uid:
            raise ValueError("Node UID changed before capacity reconciliation")
        if self.read_configuration(target, plan.node_id) != (plan.digest, plan.current):
            raise ValueError("Kubelet configuration changed after capacity preflight")
        if plan.current != plan.desired:
            self.lifecycle.runtime.command(
                target,
                [
                    "docker",
                    "--context",
                    target.docker_context,
                    "exec",
                    "-i",
                    plan.node_id,
                    "sh",
                    "-ceu",
                    WRITE,
                    "capacity-config",
                    plan.digest,
                ],
                input_data=(json.dumps(plan.desired) + "\n").encode(),
            )
        self.restart(target, owner, plan.node_id)

    def restart(self, target: Target, owner: Document, node_id: str) -> None:
        """Recheck the original owner before restarting an exact recorded container."""
        self._same_owner(target, owner)
        if node_id not in owner["nodeIds"].values():
            raise ValueError("Invalid owned node container identity")
        self.lifecycle.runtime.command(
            target,
            [
                "docker",
                "--context",
                target.docker_context,
                "exec",
                node_id,
                "systemctl",
                "restart",
                "kubelet",
            ],
        )
