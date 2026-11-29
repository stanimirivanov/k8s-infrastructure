"""Preserve the original metrics certificate imports."""

import sys

from .capabilities.resource_metrics import certificates as _implementation
from .capabilities.resource_metrics.certificates import (
    CA_ANNOTATION,
    OWNER,
    SECRET,
    CSRRefusal,
    decode,
    public_values,
    review_request,
    serving_secret,
)

__all__ = [
    "CA_ANNOTATION",
    "OWNER",
    "SECRET",
    "CSRRefusal",
    "decode",
    "public_values",
    "review_request",
    "serving_secret",
]

# Keep legacy and relocated imports on the same module state.
sys.modules[__name__] = _implementation
