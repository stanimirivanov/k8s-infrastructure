"""Project profile and Kubernetes identity without performing external operations."""

import hashlib
import json
import re
from typing import Any

from ._files import Refusal


def encoded(value: object) -> bytes:
    """Match jq -cS including its trailing newline for stable receipt digests."""
    return (
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        + "\n"
    ).encode()


def _rules(declaration: dict[str, Any]) -> list[dict[str, Any]]:
    if declaration["profile"] == "kind-perfeng-checkout":
        return [
            {
                "level": "Metadata",
                "verbs": ["create", "patch", "update", "delete", "deletecollection"],
                "resources": [{"group": "", "resources": ["secrets", "configmaps"]}],
            },
            {"level": "None"},
        ]
    audit = declaration["audit"]
    jobs = [{"group": "batch", "resources": ["jobs"]}]
    rules = []
    if audit.get("delegationClosure"):
        rules.append(
            {
                "level": "RequestResponse",
                "verbs": ["create", "patch"],
                "namespaces": [declaration["consumer"] + "-data"],
                "resources": jobs,
            }
        )
    return [
        *rules,
        {"level": "Metadata", "users": sorted(audit["metadataUsers"])},
        {
            "level": "RequestResponse",
            "verbs": ["create"],
            "namespaces": [audit["namespace"]],
            "userGroups": ["system:serviceaccounts:" + audit["jobCreatorNamespace"]],
            "resources": jobs,
        },
        {"level": "None"},
    ]


def profile(declaration: dict[str, Any]) -> dict[str, Any]:
    """Derive the same immutable binding for registration and subsequent plans."""
    result = {"declaration": declaration}
    if declaration["profile"] == "kind-baseline":
        return result
    qualification = {
        "consumer": declaration.get("consumer", "perfeng-checkout"),
        "httpsPort": int(declaration["httpsPort"]),
    }
    for key in ("databaseCapability", "approvedTemplates"):
        if declaration.get(key):
            qualification[key] = declaration[key]
    result["qualification"] = qualification
    recovery = declaration["profile"] == "kind-recovery-qualification"
    if recovery or declaration.get("metadataAudit"):
        policy: dict[str, Any] = {
            "apiVersion": "audit.k8s.io/v1",
            "kind": "Policy",
            "rules": _rules(declaration),
        }
        if recovery:
            policy["omitManagedFields"] = True
        data = encoded(policy)
        if len(data) > 65536:
            raise Refusal("The reviewed qualification audit policy exceeds its byte bound.")
        qualification["auditPolicySha256"] = hashlib.sha256(data).hexdigest()
        result["policy"] = policy
    return result


def config_identity(config: dict[str, Any], context: str) -> dict[str, str]:
    """Return only the loopback server and CA for the dedicated client context."""
    (selected,) = config["contexts"]
    (cluster,) = config["clusters"]
    (user,) = config["users"]
    if (
        selected["name"] != context
        or cluster["name"] != selected["context"]["cluster"]
        or user["name"] != selected["context"]["user"]
        or set(user["user"]) != {"client-certificate-data", "client-key-data"}
    ):
        raise Refusal("Unexpected kubeconfig context or user.")
    tls = cluster["cluster"]
    if (
        not re.fullmatch(r"https://127\.0\.0\.1:[0-9]+", tls["server"])
        or not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", tls["certificate-authority-data"])
        or tls.get("insecure-skip-tls-verify", False) is not False
        or any(
            tls.get(key) is not None
            for key in ("proxy-url", "tls-server-name", "certificate-authority")
        )
    ):
        raise Refusal("Unexpected kubeconfig endpoint or CA.")
    return {"server": tls["server"], "ca": tls["certificate-authority-data"]}
