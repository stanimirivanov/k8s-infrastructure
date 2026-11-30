"""Preserve the original Argo CD status imports."""

import sys

from .capabilities.argo_cd import status as _implementation
from .capabilities.argo_cd.status import (
    DEPLOYMENTS,
    ROLLOUT_TIMEOUT,
    STATEFULSETS,
    TOKEN,
    URL_CREDENTIALS,
    compact_message,
    diagnostic_json,
    local_kind,
    mapping,
    pod_summary,
    rollout_commands,
    wait_for_argocd,
    wait_for_workload,
    workload_diagnostics,
)

__all__ = [
    "DEPLOYMENTS",
    "ROLLOUT_TIMEOUT",
    "STATEFULSETS",
    "TOKEN",
    "URL_CREDENTIALS",
    "compact_message",
    "diagnostic_json",
    "local_kind",
    "mapping",
    "pod_summary",
    "rollout_commands",
    "wait_for_argocd",
    "wait_for_workload",
    "workload_diagnostics",
]

sys.modules[__name__] = _implementation
