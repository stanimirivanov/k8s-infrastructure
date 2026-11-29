"""Preserve the original host admission policy imports."""

import sys

from .capabilities.host_admission import policy as _implementation
from .capabilities.host_admission.policy import (
    CATEGORIES,
    GIB,
    MAX_AGE_SECONDS,
    POLICY,
    Refusal,
    digest,
    evaluate,
    integer,
    validate,
)

__all__ = [
    "CATEGORIES",
    "GIB",
    "MAX_AGE_SECONDS",
    "POLICY",
    "Refusal",
    "digest",
    "evaluate",
    "integer",
    "validate",
]

# Keep legacy and relocated imports on the same module state.
sys.modules[__name__] = _implementation
