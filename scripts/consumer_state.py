"""Preserve the original local consumer ownership imports."""

import sys

from .providers.local_kind import state as _implementation
from .providers.local_kind.state import (
    FIELDS,
    PHASES,
    Target,
    configuration,
    identity,
    load,
    read_bounded,
    remove,
    reserve,
    save,
)

__all__ = [
    "FIELDS",
    "PHASES",
    "Target",
    "configuration",
    "identity",
    "load",
    "read_bounded",
    "remove",
    "reserve",
    "save",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
