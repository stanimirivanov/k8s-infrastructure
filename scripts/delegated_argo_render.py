"""Preserve the original delegated Argo render imports."""

import sys

from .capabilities.delegated_argo import render as _implementation
from .capabilities.delegated_argo.render import (
    LABEL,
    Delegation,
    admission,
    binding,
    controllers,
    delegated_roles,
    labels,
    reference,
    render,
    resource,
    selection,
    stamp,
)

__all__ = [
    "LABEL",
    "Delegation",
    "admission",
    "binding",
    "controllers",
    "delegated_roles",
    "labels",
    "reference",
    "render",
    "resource",
    "selection",
    "stamp",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
