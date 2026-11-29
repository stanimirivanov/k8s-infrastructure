"""Preserve the original database qualification imports."""

import sys

from .capabilities.database import qualification as _implementation
from .capabilities.database.qualification import (
    admission,
    cluster,
    get,
    primary,
    probe_pod,
    pvc,
    qualify,
    retention,
    sql,
    uid_delete,
)

__all__ = [
    "admission",
    "cluster",
    "get",
    "primary",
    "probe_pod",
    "pvc",
    "qualify",
    "retention",
    "sql",
    "uid_delete",
]

# Keep legacy and relocated imports on the same module state.
sys.modules[__name__] = _implementation
