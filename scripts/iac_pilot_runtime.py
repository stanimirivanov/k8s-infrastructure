"""Preserve the original laptop OpenTofu rehearsal runtime imports."""

import sys

from .providers.local_kind.iac_pilot import runtime as _implementation
from .providers.local_kind.iac_pilot.runtime import (
    ADDRESS,
    CLUSTER_LABEL,
    DOCKER_ENDPOINT,
    MODULE,
    PACKAGE,
    PACKAGE_DIGEST,
    PROVIDER,
    ROOT,
    Runtime,
    Target,
    validate_plan,
)

__all__ = [
    "ADDRESS",
    "CLUSTER_LABEL",
    "DOCKER_ENDPOINT",
    "MODULE",
    "PACKAGE",
    "PACKAGE_DIGEST",
    "PROVIDER",
    "ROOT",
    "Runtime",
    "Target",
    "validate_plan",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
