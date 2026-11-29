"""Preserve the original delegated Argo qualification imports."""

import sys

from .capabilities.delegated_argo import qualification as _implementation
from .capabilities.delegated_argo.qualification import (
    FIXTURE,
    WORKFLOW,
    Delegation,
    Target,
    access,
    admission_checks,
    health,
    kube,
    permission_checks,
    qualify,
    resource,
    selection,
    submission,
    time,
    wait_workflow,
)

__all__ = [
    "FIXTURE",
    "WORKFLOW",
    "Delegation",
    "Target",
    "access",
    "admission_checks",
    "health",
    "kube",
    "permission_checks",
    "qualify",
    "resource",
    "selection",
    "submission",
    "time",
    "wait_workflow",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
