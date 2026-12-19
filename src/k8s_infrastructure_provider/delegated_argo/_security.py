"""Reject drift in controller authority, ownership and exposure."""

from __future__ import annotations

from typing import Any

from .. import contains  # noqa: TID252  Use the selected archive.

type Document = dict[str, Any]


def verify_ownership(expected: Document, actual: Document) -> None:
    """Refuse deletion races, incompatible pins and foreign resources."""
    wanted = expected["metadata"]["labels"]
    if actual["metadata"].get("deletionTimestamp"):
        raise ValueError("Argo resource is being removed; no implicit recreation")
    if any(actual["metadata"].get("labels", {}).get(key) != value for key, value in wanted.items()):
        raise ValueError("Foreign or incompatible Argo resource; no adoption or forced conflict")


def verify_security(expected: Document, actual: Document) -> None:
    """Defaults may add fields; they must never hide additional security authority."""
    kind = expected["kind"]
    for key in ("spec", "data", "rules", "subjects", "roleRef"):
        if key in expected and not contains(expected[key], actual.get(key)):
            raise ValueError(
                f"Delegated {expected['kind']} {expected['metadata']['name']} {key} drift; inspect the selected target"
            )
    if expected["kind"] == "ConfigMap" and expected.get("data", {}) != actual.get("data", {}):
        raise ValueError("Unexpected controller configuration/RBAC policy fields")
    if kind.startswith("ValidatingAdmission"):
        _verify_scope(expected, actual)
    if kind == "Service" and (
        actual["spec"].get("type", "ClusterIP") != "ClusterIP" or actual["spec"].get("externalIPs")
    ):
        raise ValueError("Controller service exposure changed")
    if kind in {"Deployment", "StatefulSet"}:
        _verify_pod(expected, actual)


def _verify_scope(expected: Document, actual: Document) -> None:
    kind = expected["kind"]
    if set(actual["spec"]) != set(expected["spec"]):
        raise ValueError("Unexpected admission scope, condition or parameter override")
    if kind == "ValidatingAdmissionPolicy":
        scope = actual["spec"]["matchConstraints"]
        if (
            scope.get("objectSelector", {})
            or scope.get("matchPolicy", "Equivalent") != "Equivalent"
            or scope["namespaceSelector"]
            != expected["spec"]["matchConstraints"]["namespaceSelector"]
        ):
            raise ValueError("Admission matching has been narrowed or redirected")
        if scope.get("excludeResourceRules") or any(
            rule.get("scope", "*") != "*" or rule.get("resourceNames")
            for rule in scope["resourceRules"]
        ):
            raise ValueError("Admission resource scope has been narrowed")


def _verify_pod(expected: Document, actual: Document) -> None:
    wanted = expected["spec"]["template"]["spec"]
    pod = actual["spec"]["template"]["spec"]
    for key in (
        "hostNetwork",
        "hostPID",
        "hostIPC",
        "volumes",
        "securityContext",
        "initContainers",
    ):
        if key not in wanted and pod.get(key) not in (None, False, [], {}):
            raise ValueError("Unexpected controller pod security/volume fields")
    for a, b in zip(
        [*wanted["containers"], *wanted.get("initContainers", [])],
        [*pod["containers"], *pod.get("initContainers", [])],
        strict=True,
    ):
        if a.get("securityContext", {}) != b.get("securityContext", {}):
            raise ValueError("Controller security context changed")
        if "volumeMounts" not in a and b.get("volumeMounts"):
            raise ValueError("Unexpected controller volume mounts")
