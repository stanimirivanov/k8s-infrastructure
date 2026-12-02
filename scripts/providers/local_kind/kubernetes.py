"""Run Kubernetes commands against an explicit local-kind target."""

from __future__ import annotations

import json

from . import runtime
from .profile import DelegationTarget


def kube(
    target: DelegationTarget,
    args: list[str],
    documents: list[dict] | None = None,
    *,
    request_timeout: int = 30,
    input_data: bytes | None = None,
) -> str:
    """Run kubectl with the target config, context, and time limits.

    Send supplied documents as a Kubernetes List, or raw input, on stdin. The
    provider runtime bounds the command by the active operation
    deadline and keeps private output out of diagnostics.
    """
    command = [
        "kubectl",
        "--kubeconfig",
        str(target.path("kubeconfig")),
        "--context",
        target.context,
        f"--request-timeout={request_timeout}s",
        *args,
    ]
    if documents is not None:
        if input_data is not None:
            raise ValueError("Select Kubernetes documents or raw input")
        input_data = json.dumps({"apiVersion": "v1", "kind": "List", "items": documents}).encode()
    return runtime.command(target, command, input_data=input_data)


def create_identified(target: DelegationTarget, item: dict, *, manager: str | None = None) -> dict:
    """Create one object and verify the identity returned in the create response."""
    manager_args = [] if manager is None else ["--field-manager=" + manager]
    response = json.loads(kube(target, ["create", *manager_args, "-f", "-", "-o", "json"], [item]))
    [created] = response.get("items", [response])
    expected = item["metadata"]
    actual = created["metadata"]
    if (
        created.get("kind") != item["kind"]
        or created.get("apiVersion") != item["apiVersion"]
        or actual.get("name") != expected["name"]
        or actual.get("namespace") != expected.get("namespace")
        or not isinstance(actual.get("uid"), str)
        or not actual["uid"]
    ):
        raise ValueError("Created Kubernetes fixture has an unexpected identity")
    return created
