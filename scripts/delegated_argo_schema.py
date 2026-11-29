"""Preserve the original delegated Argo schema imports."""

import sys

from .capabilities.delegated_argo import schema as _implementation
from .capabilities.delegated_argo.schema import (
    forbidden_fields,
    submission_guards,
)

__all__ = [
    "forbidden_fields",
    "submission_guards",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
