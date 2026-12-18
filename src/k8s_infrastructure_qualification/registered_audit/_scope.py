"""Select exact native audit policy rules and witness principals."""

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

type Document = dict[str, Any]
MAX_SLICE_BYTES = 1024**2
AUDIT_LOG_MAX_MIB = 16
MAX_LOG_BYTES = AUDIT_LOG_MAX_MIB * 1024**2
NATIVE_CAPTURE = "native-audit.jsonl"
JOB = "neutral-audit-job"
DENIED = "/api/v1/namespaces/default/configmaps"
CASES = ("normal", "recovery")
WINDOW_SECONDS = 15
READER = "neutral-reader"
CREATOR = "neutral-creator"


@dataclass(frozen=True)
class AuditScope:
    """Record the reviewed Job scope and exact metadata principals."""

    namespace: str
    creator_namespace: str
    users: frozenset[str]
    delegation_namespace: str | None = None

    @property
    def reader(self) -> str:
        """Identify the read-only account."""
        return f"system:serviceaccount:{self.namespace}:{READER}"

    @property
    def creator(self) -> str:
        """Identify the Job creator."""
        return f"system:serviceaccount:{self.creator_namespace}:{CREATOR}"

    def receipt(self) -> Document:
        """Describe the exact reviewed audit scope in the evidence."""
        return {
            "namespace": self.namespace,
            "jobCreatorNamespace": self.creator_namespace,
            "metadataUsers": sorted(self.users),
            "verifiedNeutralReader": self.reader,
        }

    @property
    def creator_group(self) -> str:
        """Identify the reviewed group."""
        return f"system:serviceaccounts:{self.creator_namespace}"

    @property
    def jobs(self) -> str:
        """Select the namespaced collection."""
        return f"/apis/batch/v1/namespaces/{self.namespace}/jobs"

    def window(self, case: str, uid: str) -> tuple[tuple[str, str], ...]:
        """Use distinct native requests to delimit the selected refresh."""
        base = f"/api/v1/namespaces/{self.namespace}"
        start = urlencode({"labelSelector": f"audit-window={case}-start"})
        end = urlencode({"labelSelector": f"audit-window={case}-end"})
        pods = urlencode({"labelSelector": f"batch.kubernetes.io/controller-uid={uid}"})
        return (
            ("list", f"{base}/configmaps?{start}"),
            ("get", f"{self.jobs}/{JOB}"),
            ("list", f"{base}/pods?{pods}"),
            ("list", f"{base}/configmaps?{end}"),
        )


DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _synthetic_namespace(namespace: str) -> bool:
    return (
        DNS_LABEL.fullmatch(namespace) is not None
        and namespace != "default"
        and not namespace.startswith("kube-")
    )


def audit_scope(policy: object) -> AuditScope:
    """Accept only the native policy that is scoped for qualification."""
    try:
        if not isinstance(policy, dict) or set(policy) != {
            "apiVersion",
            "kind",
            "omitManagedFields",
            "rules",
        }:
            raise ValueError
        *delegation, metadata, witness, fallback = policy["rules"]
        delegation_namespace = _delegation(delegation)
        users = metadata["users"]
        [namespace] = witness["namespaces"]
        [group] = witness["userGroups"]
        prefix = "system:serviceaccounts:"
        if not group.startswith(prefix) or not _synthetic_namespace(namespace):
            raise ValueError
        creator_namespace = group.removeprefix(prefix)
        if not _synthetic_namespace(creator_namespace):
            raise ValueError
        if (
            policy["apiVersion"] != "audit.k8s.io/v1"
            or policy["kind"] != "Policy"
            or policy["omitManagedFields"] is not True
            or not isinstance(users, list)
            or not users
            or not all(
                isinstance(user, str)
                and re.fullmatch(r"[^\x00-\x1f\x7f*]+", user)
                and not user.isspace()
                and user != "system:anonymous"
                for user in users
            )
            or len(set(users)) != len(users)
            or metadata != {"level": "Metadata", "users": users}
            or witness
            != {
                "level": "RequestResponse",
                "verbs": ["create"],
                "namespaces": [namespace],
                "userGroups": [group],
                "resources": [{"group": "batch", "resources": ["jobs"]}],
            }
            or fallback != {"level": "None"}
        ):
            raise ValueError
        scope = AuditScope(namespace, creator_namespace, frozenset(users), delegation_namespace)
        if (
            scope.reader not in scope.users
            or scope.creator in scope.users
            or delegation_namespace in {namespace, creator_namespace}
        ):
            raise ValueError
    except (AttributeError, TypeError, KeyError, ValueError):
        raise ValueError(
            "Reviewed native audit policy lacks the narrow neutral proof scope"
        ) from None
    return scope


def _delegation(rules: list[Document]) -> str | None:
    if not rules:
        return None
    [rule] = rules
    [data] = rule["namespaces"]
    if (
        not isinstance(data, str)
        or not data.endswith("-data")
        or not _synthetic_namespace(data)
        or rule
        != {
            "level": "RequestResponse",
            "verbs": ["create", "patch"],
            "namespaces": [data],
            "resources": [{"group": "batch", "resources": ["jobs"]}],
        }
    ):
        raise ValueError
    return data
