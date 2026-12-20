"""Bounded scheduler/restart proof for an explicitly approved disposable kind target."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from k8s_infrastructure_provider.capacity import Repair
    from k8s_infrastructure_provider.isolated import Target

type Document = dict[str, Any]


def _progress(message: str) -> None:
    sys.stdout.write(f"Capacity qualification: {message}\n")
    sys.stdout.flush()


@dataclass
class Qualification:
    """Collect disposable scheduler evidence with the selected provider and image pins."""

    capacity: Repair
    selection: Callable[[], Document]
    label: str

    def kube(self, target: Target, args: list[str]) -> str:
        """Run a bounded read or wait on the dedicated context."""
        return self.capacity.client(target).run(args)

    def preview(self, target: Target) -> Document:
        """Pure target/fixture plan; neither ownership files nor a cluster are read."""
        if not target.consumer.startswith("qual-"):
            raise ValueError("Capacity qualification requires a disposable qual- consumer")
        return {
            **self.capacity.preview(target, "qualify"),
            "namespace": target.consumer + "-capacity",
            "priorityClass": self.priority_class(target),
            "fixtureImage": self.selection()["probes"]["client"],
            "maximumConcurrentPods": 3,
            "effects": [
                "Require an existing, exactly owned, healthy foundation-only disposable cluster",
                "Restart both recorded kubelets; verify original owner, node UIDs and safe envelopes",
                "Prove reconciliation is idempotent after restart",
                "Create only the absent neutral non-default PriorityClass with priority zero and Never preemption",
                "On each node create one bounded positive control and CPU/memory over-envelope probes",
                "Require native Unschedulable evidence; delete only exact fixture Pod UIDs on success",
            ],
            "onFailure": "Stop and retain PriorityClass, namespace, remaining Pods and cluster; no automatic cleanup or deletion",
            "exclusions": [
                "cluster creation/deletion",
                "retained-target repair",
                "resize",
                "full-stack capacity acceptance",
            ],
        }

    def priority_class(self, target: Target) -> Document:
        """Priority admission derives Pod preemption policy from this non-default class."""
        return {
            "apiVersion": "scheduling.k8s.io/v1",
            "kind": "PriorityClass",
            "metadata": {
                "name": target.consumer + "-capacity-probe",
                "labels": {self.label: target.consumer},
            },
            "value": 0,
            "globalDefault": False,
            "preemptionPolicy": "Never",
            "description": "Non-preempting disposable capacity qualification probes only.",
        }

    def check_priority_class(self, target: Target, uid: str) -> None:
        """Refuse class replacement or policy changes before admitting more probes."""
        expected = self.priority_class(target)
        value = json.loads(
            self.kube(target, ["get", "priorityclass", expected["metadata"]["name"], "-o", "json"])
        )
        metadata = value["metadata"]
        if (
            metadata.get("uid") != uid
            or metadata.get("deletionTimestamp")
            or metadata.get("labels", {}).get(self.label) != target.consumer
            or value.get("value") != 0
            or value.get("globalDefault", False) is not False
            or value.get("preemptionPolicy") != "Never"
        ):
            raise ValueError("Capacity qualification PriorityClass identity or policy changed")

    def pod(self, target: Target, role: str, probe: str) -> Document:
        """Over-envelope Pods cannot bind; they never consume their declared large limits."""
        limits = self.capacity.lifecycle.profiles.scheduler_envelopes(target)[role]
        requests = {"cpu": "20m", "memory": "32Mi"}
        if probe == "cpu":
            requests["cpu"] = f"{limits['cpuMillicores'] + 1}m"
        elif probe == "memory":
            requests["memory"] = str(limits["memoryBytes"] + 1024**2)
        elif probe != "positive":
            raise ValueError("Unknown capacity probe")
        return {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": role + "-" + probe, "namespace": target.consumer + "-capacity"},
            "spec": {
                "automountServiceAccountToken": False,
                "restartPolicy": "Never",
                "priorityClassName": self.priority_class(target)["metadata"]["name"],
                # A matching explicit policy also makes admission fail closed if the
                # class is replaced with a preempting definition after preflight.
                "preemptionPolicy": "Never",
                "activeDeadlineSeconds": 600,
                "nodeSelector": {self.label: target.consumer, "k8s-infrastructure.io/role": role},
                "tolerations": [
                    {
                        "key": "node-role.kubernetes.io/control-plane",
                        "operator": "Exists",
                        "effect": "NoSchedule",
                    }
                ],
                "securityContext": {
                    "runAsNonRoot": True,
                    "runAsUser": 10001,
                    "runAsGroup": 10001,
                    "seccompProfile": {"type": "RuntimeDefault"},
                },
                "containers": [
                    {
                        "name": "probe",
                        "image": self.selection()["probes"]["client"],
                        "command": ["sleep", "600"],
                        "securityContext": {
                            "allowPrivilegeEscalation": False,
                            "readOnlyRootFilesystem": True,
                            "capabilities": {"drop": ["ALL"]},
                        },
                        "resources": {
                            "requests": requests,
                            "limits": {
                                "cpu": requests["cpu"] if probe == "cpu" else "100m",
                                "memory": requests["memory"] if probe == "memory" else "64Mi",
                            },
                        },
                    }
                ],
            },
        }

    def observe_pod(self, target: Target, namespace: str, name: str, uid: str) -> Document:
        """Verify the live probe UID and non-preempting priority."""
        value: Document = json.loads(
            self.kube(target, ["-n", namespace, "get", "pod", name, "-o", "json"])
        )
        if value["metadata"].get("uid") != uid or value["metadata"].get("deletionTimestamp"):
            raise ValueError("Capacity fixture Pod identity changed")
        spec = value["spec"]
        if (
            spec.get("priorityClassName") != self.priority_class(target)["metadata"]["name"]
            or spec.get("preemptionPolicy") != "Never"
            or spec.get("priority") != 0
        ):
            raise ValueError("Capacity probe admission changed the non-preemption contract")
        return value

    def wait_probe(self, target: Target, name: str, uid: str, role: str, probe: str) -> Document:
        """API/image failures never count as a scheduler denial or positive control."""
        deadline = time.monotonic() + 120
        while True:
            value = self.observe_pod(target, target.consumer + "-capacity", name, uid)
            evidence = _result(value, uid, f"{target.name}-{role}", probe)
            if evidence:
                return evidence
            if time.monotonic() >= deadline:
                raise ValueError(
                    "Capacity probe did not reach its required native result within 120s"
                )
            time.sleep(2)

    def guard(self, target: Target, owner: Document, uids: dict[str, str]) -> None:
        """Bind every phase to the original creation claim, node containers and API UIDs."""
        if self.capacity.lifecycle.owned(target) != owner:
            raise ValueError("Capacity qualification owner changed")
        self.capacity.measure(target, uids=uids)

    def check_namespace(self, target: Target, namespace: str, uid: str) -> None:
        """Require the original namespace UID and a live namespace."""
        value = json.loads(self.kube(target, ["get", "namespace", namespace, "-o", "json"]))
        if value["metadata"].get("uid") != uid or value["metadata"].get("deletionTimestamp"):
            raise ValueError("Capacity qualification namespace identity changed")

    def delete_probe(self, target: Target, namespace: str, name: str, uid: str) -> None:
        """Delete only the probe with the original UID at the API server."""
        self.capacity.client(target).run(
            ["delete", "--raw", f"/api/v1/namespaces/{namespace}/pods/{name}", "-f", "-"],
            input_data=json.dumps(
                {"apiVersion": "v1", "kind": "DeleteOptions", "preconditions": {"uid": uid}}
            ).encode(),
        )
        self.kube(target, ["-n", namespace, "wait", "--for=delete", "pod/" + name, "--timeout=60s"])

    def qualify(self, target: Target) -> Document:
        """Operate only a previously created disposable foundation; preserve failures."""
        plan = self.preview(target)
        self.capacity.lifecycle.health(target)
        owner = self.capacity.lifecycle.owned(target)
        self.capacity.preflight_workloads(target)
        nodes = self.capacity.observations(target)
        uids = {role: value["metadata"]["uid"] for role, value in nodes.items()}
        self.guard(target, owner, uids)
        return self._run(target, owner, uids, plan["namespace"])

    def _run(
        self, target: Target, owner: Document, uids: dict[str, str], namespace: str
    ) -> Document:
        if self.kube(
            target, ["get", "namespace", namespace, "--ignore-not-found", "-o", "name"]
        ).strip():
            raise ValueError(
                "Capacity qualification namespace exists; inspect retained fixtures before retry"
            )
        policy = self.priority_class(target)
        policy_name = policy["metadata"]["name"]
        if self.kube(
            target, ["get", "priorityclass", policy_name, "--ignore-not-found", "-o", "name"]
        ).strip():
            raise ValueError(
                "Capacity qualification PriorityClass exists; inspect retained fixtures before retry"
            )
        _progress("verifying kubelet restart and idempotence stages.")
        for node_id in owner["nodeIds"].values():
            self.guard(target, owner, uids)
            self.capacity.restart(target, owner, node_id)
            self.capacity.wait_allocatable(target)
            self.capacity.lifecycle.health(target)
            self.guard(target, owner, uids)
        reconciliation = self.capacity.configure(target)
        if reconciliation["restartedNodes"]:
            raise ValueError("Capacity reconciliation was not idempotent after restart")
        self.guard(target, owner, uids)
        _progress("creating neutral non-preempting PriorityClass.")
        client = self.capacity.client(target)
        policy_uid = client.create_identified(policy)["metadata"]["uid"]
        self.check_priority_class(target, policy_uid)
        _progress("creating neutral namespace.")
        namespace_uid = client.create_identified(
            {
                "apiVersion": "v1",
                "kind": "Namespace",
                "metadata": {"name": namespace, "labels": {self.label: target.consumer}},
            }
        )["metadata"]["uid"]
        evidence = self._probes(target, owner, uids, namespace_uid, policy_uid)
        if self.capacity.configure(target)["restartedNodes"]:
            raise ValueError("Post-fixture reconciliation unexpectedly changed capacity")
        self.guard(target, owner, uids)
        self.check_priority_class(target, policy_uid)
        return {
            "cluster": target.name,
            "context": target.context,
            "incarnation": owner["incarnation"],
            "nodeUIDs": uids,
            "nodeIds": owner["nodeIds"],
            "schedulerEvidence": evidence,
            "kubeletRestart": "observed on original nodes",
            "reconciliation": "idempotent",
            "namespaceUID": namespace_uid,
            "priorityClass": {
                "name": policy_name,
                "uid": policy_uid,
                "value": 0,
                "preemptionPolicy": "Never",
                "globalDefault": False,
            },
            "fixtureRetention": "Pods UID-deleted on success; PriorityClass, empty namespace and cluster retained",
            "notQualified": [
                "legacy retained-target repair",
                "full FleetIQ stack",
                "larger profile",
                "host isolation",
            ],
        }

    def _probes(
        self,
        target: Target,
        owner: Document,
        uids: dict[str, str],
        namespace_uid: str,
        policy_uid: str,
    ) -> Document:
        client = self.capacity.client(target)
        namespace = target.consumer + "-capacity"
        evidence: Document = {}
        for role in uids:
            fixtures = []
            evidence[role] = {}
            for probe in ("positive", "cpu", "memory"):
                self.guard(target, owner, uids)
                self.check_namespace(target, namespace, namespace_uid)
                self.check_priority_class(target, policy_uid)
                desired = self.pod(target, role, probe)
                _progress(f"creating {role}/{probe} probe.")
                actual = client.create_identified(desired)
                name, uid = desired["metadata"]["name"], actual["metadata"]["uid"]
                fixtures.append((name, uid))
                evidence[role][probe] = self.wait_probe(target, name, uid, role, probe)
            # Repeat the positive control after both denials to exclude a dead node.
            name, uid = fixtures[0]
            self.wait_probe(target, name, uid, role, "positive")
            for name, uid in fixtures:
                self.guard(target, owner, uids)
                self.check_namespace(target, namespace, namespace_uid)
                self.delete_probe(target, namespace, name, uid)
        return evidence


def _result(value: Document, uid: str, node: str, probe: str) -> Document | None:
    status = value.get("status", {})
    if probe == "positive":
        ready = any(
            c.get("type") == "Ready" and c.get("status") == "True"
            for c in status.get("conditions", [])
        )
        if ready and value["spec"].get("nodeName") == node:
            return {"podUID": uid, "positiveControl": "ready on selected node"}
    else:
        if value.get("spec", {}).get("nodeName") or status.get("phase") not in (
            None,
            "Pending",
        ):
            raise ValueError("Over-envelope fixture bound or ran; capacity qualification failed")
        denied = any(
            c.get("type") == "PodScheduled"
            and c.get("status") == "False"
            and c.get("reason") == "Unschedulable"
            and f"Insufficient {probe}" in c.get("message", "")
            for c in status.get("conditions", [])
        )
        if denied and status.get("phase") == "Pending":
            return {
                "podUID": uid,
                "resource": probe,
                "schedulerRejection": "Insufficient " + probe,
            }
    return None
