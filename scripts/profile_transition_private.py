"""Preserve the original transition configuration and shell imports."""

import sys

from .providers.local_kind.transition import private as _implementation
from .providers.local_kind.transition.private import (
    BACKUP,
    PREFIX,
    PREFLIGHT,
    READ_BACKUP,
    REPAIR_HASH,
    VERIFY_PATHS,
    WRITE,
    Target,
    backup_configuration,
    current_hash,
    digest,
    encoded,
    execute,
    read_configuration,
    repair_hash,
    runtime,
    write,
)

__all__ = [
    "BACKUP",
    "PREFLIGHT",
    "PREFIX",
    "READ_BACKUP",
    "REPAIR_HASH",
    "VERIFY_PATHS",
    "WRITE",
    "Target",
    "backup_configuration",
    "current_hash",
    "digest",
    "encoded",
    "execute",
    "read_configuration",
    "repair_hash",
    "runtime",
    "write",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
