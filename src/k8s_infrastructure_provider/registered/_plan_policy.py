"""Recognize only the qualified OpenTofu plan format and reviewed kind topology."""

import json
from typing import Any

from ._files import Refusal

type Record = dict[str, Any]
PROVIDER = "registry.terraform.io/elioseverojunior/kind"
VERSION = "1.13.10"
CONTROL = "node-role.kubernetes.io/control-plane"
AUDIT = "/etc/kubernetes/qualification-audit-policy.json"
LOG = "/var/log/qualification-audit"
ADDRESS = "kind_cluster.baseline"


def require(condition: object, reason: str) -> None:
    """Reject without disclosing native tool output."""
    if not condition:
        raise Refusal(reason)


def version(data: Record) -> None:
    """Gate all version-sensitive checks, including archive and backend inspection."""
    require(
        data.get("terraform_version") == VERSION
        and data.get("provider_selections") == {PROVIDER: "0.0.4"},
        "Use OpenTofu 1.13.10 and the reviewed kind 0.0.4 lock. Requalify saved plans before upgrading.",
    )


def backend(trace: bytes, state: str) -> None:
    """Require both exact trace records for the default local backend."""
    expected = {
        "Meta.BackendForLocalPlan: instantiated backend of type *local.Local",
        'backend/local: state manager for workspace "default" will:\n'
        f" - read initial snapshot from {state}\n - write new snapshots to {state}\n - create any backup at {state}.backup",
    }
    for line in trace.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("@level") == "trace":
            expected.discard(event.get("@message"))
    require(
        not expected,
        "The saved plan backend differs from the registered local state or its trace changed. Check OpenTofu 1.13.10.",
    )


def _configuration(data: Record, variables: Record) -> bool:
    actual = {
        k: v["value"]
        for k, v in data["variables"].items()
        if k != "audit_policy_path" or v["value"] is not None
    }
    config = data["configuration"]
    root = config["root_module"]
    (resource,) = root["resources"]
    return bool(
        data["format_version"] == "1.2"
        and data["terraform_version"] == VERSION
        and data["errored"] is False
        and actual == variables
        and config["provider_config"]
        == {"kind": {"name": "kind", "full_name": PROVIDER, "version_constraint": "0.0.4"}}
        and not root.get("module_calls")
        and not root.get("outputs")
        and resource["address"] == ADDRESS
        and resource["provider_config_key"] == "kind"
        and not resource.get("provisioners")
        and not any(data.get(k) for k in ("resource_drift", "deferred_changes", "output_changes"))
    )


def _resource(data: Record, intent: str) -> Record:
    (item,) = data["resource_changes"]
    change = item["change"]
    if (
        item["address"] != ADDRESS
        or item["mode"] != "managed"
        or item["provider_name"] != PROVIDER
        or item.get("previous_address") is not None
        or item.get("deposed") is not None
        or change.get("importing") is not None
    ):
        raise ValueError
    if intent == "destroy" and change["actions"] == ["delete"] and change.get("after") is None:
        return dict(change["before"])
    if intent == "create" and change["actions"] == ["create"]:
        return dict(change["after"])
    raise ValueError


def _audit(node: Record, path: str) -> bool:
    (mount,) = node["extra_mounts"]
    (patch,) = node["kubeadm_config_patches"]
    server = json.loads(patch)["apiServer"]
    args = server["extraArgs"]
    volumes = server["extraVolumes"]
    return bool(
        mount["host_path"] == path
        and mount["container_path"] == AUDIT
        and mount["read_only"] is True
        and args["audit-log-mode"] == "blocking-strict"
        and args["audit-policy-file"] == AUDIT
        and args["audit-log-path"] == LOG + "/audit.log"
        and args["audit-log-format"] == "json"
        and any(
            v["hostPath"] == v["mountPath"] == AUDIT
            and v["pathType"] == "File"
            and v["readOnly"] is True
            for v in volumes
        )
        and any(
            v["hostPath"] == v["mountPath"] == LOG and v["pathType"] == "DirectoryOrCreate"
            for v in volumes
        )
    )


def _checkout(resource: Record, variables: Record) -> bool:
    nodes = resource["node"]
    port = variables["https_port"]
    listener = {
        "container_port": port,
        "host_port": port,
        "listen_address": "127.0.0.1",
        "protocol": "TCP",
    }
    labels = [
        {"workload": "control-plane"},
        {"workload": "performance-generator", "perfeng.io/node-type": "generator"},
        {"workload": "sut", "perfeng.io/node-type": "sut"},
    ]
    for node, expected in zip(nodes, labels, strict=True):
        expected.update(
            {
                "k8s-infrastructure.io/consumer": "perfeng-checkout",
                "k8s-infrastructure.io/role": node["role"],
            }
        )
        if expected != node["labels"]:
            return False
        if node["role"] == "control-plane" and "audit_policy_path" in variables:
            if not _audit(node, variables["audit_policy_path"]):
                return False
        elif node.get("extra_mounts") or node.get("kubeadm_config_patches"):
            return False
    return bool(
        resource["networking"]["disable_default_cni"] is True
        and resource["networking"]["kube_proxy_mode"] == "none"
        and resource["wait_for_ready"] == 0
        and resource["wait_for_nodes_ready"] is False
        and [node.get("extra_port_mappings") or [] for node in nodes] == [[], [], [listener]]
    )


def topology(data: Record, variables: Record, intent: str) -> Record:
    """Project expected names and labels only after checking the single resource."""
    try:
        resource = _resource(data, intent)
        cluster = variables["cluster_name"]
        nodes = resource["node"]
        checkout = "https_port" in variables and "consumer" not in variables
        roles = ["control-plane", "worker", "worker"] if checkout else ["control-plane", "worker"]
        if (
            _configuration(data, variables)
            and resource["name"] == cluster
            and resource["networking"]["api_server_address"] == "127.0.0.1"
            and [n["role"] for n in nodes] == roles
            and (not checkout or _checkout(resource, variables))
        ):
            return {
                cluster + "-" + role + ("2" if i == 2 else ""): (nodes[i].get("labels") or {})
                | ({CONTROL: ""} if i == 0 else {})
                for i, role in enumerate(roles)
            }
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    raise Refusal(
        "Check the reviewed profile and OpenTofu 1.13.10 show format 1.2 before retrying."
    )


def inventory(items: list[Record], expected: Record) -> list[Record]:
    """Require an exact, Ready inventory including role placement."""
    nodes = []
    for item in items:
        name = item["metadata"]["name"]
        labels = item["metadata"]["labels"]
        ready = any(
            c["type"] == "Ready" and c["status"] == "True" for c in item["status"]["conditions"]
        )
        if (
            name in expected
            and ready
            and expected[name].items() <= labels.items()
            and (CONTROL in labels) == (CONTROL in expected[name])
        ):
            nodes.append({"name": name, "labels": labels, "ready": True})
    require(
        len(nodes) == len(items) and sorted(n["name"] for n in nodes) == sorted(expected),
        "Unexpected baseline node inventory, role placement, or readiness.",
    )
    return nodes
