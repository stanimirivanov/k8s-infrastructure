"""Preserve the original local-kind capacity policy imports."""

import sys

from .providers.local_kind.capacity import policy as _implementation
from .providers.local_kind.capacity.policy import (
    CPU_HEADROOM_M,
    EVICTION_MEMORY,
    MEMORY_HEADROOM,
    POLICY,
    AllocatableMismatch,
    envelope,
    kubelet_configuration,
    pod_requests,
    quantity,
    reservations,
    verify_allocatable,
)

__all__ = [
    "CPU_HEADROOM_M",
    "EVICTION_MEMORY",
    "MEMORY_HEADROOM",
    "POLICY",
    "AllocatableMismatch",
    "envelope",
    "kubelet_configuration",
    "pod_requests",
    "quantity",
    "reservations",
    "verify_allocatable",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
