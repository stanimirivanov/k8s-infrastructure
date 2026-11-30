"""Preserve the original local-kind capacity qualification imports."""

import sys

from .providers.local_kind.capacity import qualification as _implementation
from .providers.local_kind.capacity.qualification import (
    check_namespace,
    check_priority_class,
    delete_probe,
    guard,
    observe_pod,
    pod,
    preview,
    priority_class,
    qualify,
    wait_probe,
)

__all__ = [
    "check_namespace",
    "check_priority_class",
    "delete_probe",
    "guard",
    "observe_pod",
    "pod",
    "preview",
    "priority_class",
    "qualify",
    "wait_probe",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
