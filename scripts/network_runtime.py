"""Preserve the original networking runtime imports."""

import sys

from .capabilities.network import runtime as _implementation
from .capabilities.network.runtime import (
    apply_objects,
    comparable_spec,
    consumer_lifecycle,
    health,
    install,
    install_apis,
    inventory,
    listener_available,
    observe,
    require_fresh_cni,
    require_profile,
    resume,
    verify_pod_template,
    wait_controller,
)

__all__ = [
    "apply_objects",
    "comparable_spec",
    "consumer_lifecycle",
    "health",
    "install",
    "install_apis",
    "inventory",
    "listener_available",
    "observe",
    "require_fresh_cni",
    "require_profile",
    "resume",
    "verify_pod_template",
    "wait_controller",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
