"""Preserve the original database policy imports."""

import sys

from .capabilities.database import policy as _implementation
from .capabilities.database.policy import (
    configure,
    health,
    inspect_namespaces,
    objects,
)

__all__ = [
    "configure",
    "health",
    "inspect_namespaces",
    "objects",
]

# Keep legacy and relocated imports on the same module state.
sys.modules[__name__] = _implementation
