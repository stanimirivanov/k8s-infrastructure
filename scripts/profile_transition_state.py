"""Preserve the original transition journal and lock imports."""

import sys

from .providers.local_kind.transition import state as _implementation
from .providers.local_kind.transition.state import (
    FORMAT,
    PHASES,
    ROLES,
    STAGES,
    Target,
    digest,
    encoded,
    exclusive,
    exists,
    load,
    locked,
    read,
    reject_pending,
    replace,
    save,
    sync_directory,
    validate_request,
)

__all__ = [
    "FORMAT",
    "PHASES",
    "ROLES",
    "STAGES",
    "Target",
    "digest",
    "encoded",
    "exclusive",
    "exists",
    "load",
    "locked",
    "read",
    "reject_pending",
    "replace",
    "save",
    "sync_directory",
    "validate_request",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
