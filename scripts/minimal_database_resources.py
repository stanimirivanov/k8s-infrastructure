"""Preserve the original minimal-demo database resource imports."""

import sys

from .providers.local_kind.minimal_demo.database import resources as _implementation
from .providers.local_kind.minimal_demo.database.resources import (
    STARTUP,
    Target,
    controllers,
    network,
    rendered_bounds,
    required_images,
    stage_fit,
    workloads,
)

__all__ = [
    "STARTUP",
    "Target",
    "controllers",
    "network",
    "rendered_bounds",
    "required_images",
    "stage_fit",
    "workloads",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
