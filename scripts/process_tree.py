"""Preserve the original subprocess cleanup import."""

import sys

from .runtime import processes as _implementation
from .runtime.processes import terminate

__all__ = ["terminate"]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
