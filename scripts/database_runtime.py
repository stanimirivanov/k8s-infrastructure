"""Preserve the original database runtime imports."""

import sys

from .capabilities.database import runtime as _implementation
from .capabilities.database.runtime import (
    BUILTINS,
    apply_objects,
    health,
    install,
    inventory,
    materialize,
    observe,
    reference,
    verify_driver,
)

__all__ = [
    "BUILTINS",
    "apply_objects",
    "health",
    "install",
    "inventory",
    "materialize",
    "observe",
    "reference",
    "verify_driver",
]

# Keep legacy and relocated imports on the same module state.
sys.modules[__name__] = _implementation
