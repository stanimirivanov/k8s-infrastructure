"""Preserve the original minimal-demo Argo fence imports."""

import sys

from .providers.local_kind.minimal_demo.argo import fence as _implementation
from .providers.local_kind.minimal_demo.argo.fence import (
    ACTIVATION_SECONDS,
    FENCE_CONFIG,
    await_admission,
    confirm_admission,
    confirm_gitops_frozen,
    documents_for,
    gitops_policy_name,
    is_closed,
    policy_name,
    read_fence,
    set_closed,
)

__all__ = [
    "ACTIVATION_SECONDS",
    "FENCE_CONFIG",
    "await_admission",
    "confirm_admission",
    "confirm_gitops_frozen",
    "documents_for",
    "gitops_policy_name",
    "is_closed",
    "policy_name",
    "read_fence",
    "set_closed",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
