"""Preserve the original networking resource imports."""

import sys

from .capabilities.network import resources as _implementation
from .capabilities.network.resources import (
    CONTROLLERS,
    EXTRA_MEMORY,
    INIT,
    MAIN,
    MIB,
    ROLE,
    ROLES,
    SYSTEM,
    SYSTEM_CPU_LIMIT,
    configure,
    controllers,
    normalized,
    pod_bounds,
    quantity,
    rendered_bounds,
    required_images,
    resources,
    roles_for,
    selection,
    stage_fit,
)

__all__ = [
    "CONTROLLERS",
    "EXTRA_MEMORY",
    "INIT",
    "MAIN",
    "MIB",
    "ROLE",
    "ROLES",
    "SYSTEM",
    "SYSTEM_CPU_LIMIT",
    "configure",
    "controllers",
    "normalized",
    "pod_bounds",
    "quantity",
    "rendered_bounds",
    "required_images",
    "resources",
    "roles_for",
    "selection",
    "stage_fit",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
