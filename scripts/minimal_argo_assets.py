"""Preserve the original minimal-demo Argo asset imports."""

import sys

from .providers.local_kind.minimal_demo.argo import assets as _implementation
from .providers.local_kind.minimal_demo.argo.assets import (
    ARGO,
    CLI,
    CONTROLLERS,
    DEX,
    EXECUTOR,
    IMAGES,
    REDIS,
    WORKFLOW,
    bound_controllers,
    controller_documents,
    controller_names,
    required_images,
    selection,
)

__all__ = [
    "ARGO",
    "CLI",
    "CONTROLLERS",
    "DEX",
    "EXECUTOR",
    "IMAGES",
    "REDIS",
    "WORKFLOW",
    "bound_controllers",
    "controller_documents",
    "controller_names",
    "required_images",
    "selection",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
