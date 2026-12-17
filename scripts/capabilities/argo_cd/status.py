"""Bounded readiness checks and safe diagnostics for Argo CD controllers."""

from __future__ import annotations

import json
from typing import Any

from src.k8s_infrastructure_provider.rollout import compat, workload_summary

from ... import local_kind

TOKEN = compat.TOKEN
URL_CREDENTIALS = compat.URL_CREDENTIALS
compact_message = compat.compact_message
mapping = compat.mapping
pod_summary = compat.pod_summary

ROLLOUT_TIMEOUT = 300
DEPLOYMENTS = (
    "argocd-applicationset-controller",
    "argocd-dex-server",
    "argocd-notifications-controller",
    "argocd-redis",
    "argocd-repo-server",
    "argocd-server",
)
STATEFULSETS = ("argocd-application-controller",)


def rollout_commands(kube: list[str]) -> list[list[str]]:
    """Build bounded rollout checks for the reviewed non-HA installation."""
    commands = [
        [*kube, "rollout", "status", f"deployment/{name}", f"--timeout={ROLLOUT_TIMEOUT}s"]
        for name in DEPLOYMENTS
    ]
    commands.extend(
        [*kube, "rollout", "status", f"statefulset/{name}", f"--timeout={ROLLOUT_TIMEOUT}s"]
        for name in STATEFULSETS
    )
    return commands


def diagnostic_json(command: list[str]) -> dict[str, Any] | None:
    """Read one diagnostic object without replacing the original failure."""
    try:
        output = local_kind.run(command)
        if not output.strip():
            return None
        value = json.loads(output)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def workload_diagnostics(kube: list[str], kind: str, name: str) -> list[str]:
    """Read concise status for one controller and its Pods."""
    workload = diagnostic_json([*kube, "get", kind, name, "-o", "json"])
    pods = diagnostic_json(
        [*kube, "get", "pods", "-l", f"app.kubernetes.io/name={name}", "-o", "json"]
    )
    return workload_summary(kind, name, workload, pods)


def wait_for_workload(kube: list[str], kind: str, name: str) -> None:
    """Wait for one controller and diagnose a bounded rollout failure."""
    target = f"Argo CD {kind} {name}"
    print(f"Waiting for {target} rollout ({ROLLOUT_TIMEOUT}s)...", flush=True)
    try:
        local_kind.run(
            [*kube, "rollout", "status", f"{kind}/{name}", f"--timeout={ROLLOUT_TIMEOUT}s"]
        )
    except (OSError, ValueError) as error:
        for line in workload_diagnostics(kube, kind, name):
            print(line, flush=True)
        raise ValueError(
            f"{target} did not complete its rollout within {ROLLOUT_TIMEOUT}s"
        ) from error


def wait_for_argocd(kube: list[str]) -> None:
    """Wait for every controller in the reviewed non-HA installation."""
    for name in DEPLOYMENTS:
        wait_for_workload(kube, "deployment", name)
    for name in STATEFULSETS:
        wait_for_workload(kube, "statefulset", name)
