"""Preserve the original bootstrap failure imports."""

import sys

from .runtime import diagnostics as _implementation
from .runtime.diagnostics import CommandFailure, Failure, IdentityMismatch, evidence, phase

__all__ = ["CommandFailure", "Failure", "IdentityMismatch", "evidence", "phase"]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
