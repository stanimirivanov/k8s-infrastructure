"""Preserve the original delegated Argo policy imports."""

import sys

from .capabilities.delegated_argo import policy as _implementation
from .capabilities.delegated_argo.policy import (
    Delegation,
    admission,
    binding,
    delegated_roles,
    labels,
    resource,
    rule,
    stamp,
    submission_guards,
)

__all__ = [
    "Delegation",
    "admission",
    "binding",
    "delegated_roles",
    "labels",
    "resource",
    "rule",
    "stamp",
    "submission_guards",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
