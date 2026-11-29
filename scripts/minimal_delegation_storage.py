"""Preserve the original delegation storage imports."""

import sys

from .providers.local_kind.minimal_demo.delegation import storage as _implementation
from .providers.local_kind.minimal_demo.delegation.storage import (
    PROBE_IMAGE,
    qualify_storage,
    validate_binding,
)

__all__ = [
    "PROBE_IMAGE",
    "qualify_storage",
    "validate_binding",
]

# Share module state with the grouped implementation.
sys.modules[__name__] = _implementation
