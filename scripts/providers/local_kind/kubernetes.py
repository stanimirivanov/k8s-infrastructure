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
) -> str:
    """Run kubectl with the target config, context, and time limits.

    Send supplied documents as a Kubernetes List on stdin. The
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
    return runtime.command(
        target,
        command,
        input_data=json.dumps({"apiVersion": "v1", "kind": "List", "items": documents}).encode()
        if documents is not None
        else None,
    )
