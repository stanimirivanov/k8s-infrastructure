"""Preserve the original networking fixture imports."""

import sys

from .capabilities.network import fixtures as _implementation
from .capabilities.network.fixtures import (
    namespaces,
    policies,
    resource,
    routes,
    workloads,
)

__all__ = [
    "namespaces",
    "policies",
    "resource",
    "routes",
    "workloads",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
