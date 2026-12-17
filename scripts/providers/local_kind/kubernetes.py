"""Run Kubernetes commands against an explicit local-kind target."""

from __future__ import annotations

from functools import partial

from src.k8s_infrastructure_provider import Kubectl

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
    return Kubectl(target.path("kubeconfig"), target.context, partial(runtime.command, target)).run(
        args, documents, request_timeout=request_timeout, input_data=input_data
    )


def create_identified(target: DelegationTarget, item: dict, *, manager: str | None = None) -> dict:
    """Create one object and verify the identity returned in the create response."""
    return Kubectl(
        target.path("kubeconfig"), target.context, partial(runtime.command, target)
    ).create_identified(item, manager=manager)
