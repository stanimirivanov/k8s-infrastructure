"""Preserve the original transition runtime imports."""

import sys

from .providers.local_kind.transition import runtime as _implementation
from .providers.local_kind.transition.runtime import (
    FORMAT,
    ROLES,
    TRANSITION_TEST_PROFILE,
    AfterEffect,
    Target,
    advance,
    bind,
    capacity,
    check_caps,
    execute,
    finalize,
    foundation,
    guarded,
    lifecycle,
    node_ready,
    owner,
    preflight,
    private,
    runtime,
    store,
    successor_owner,
    time,
    wait_node,
)

__all__ = [
    "FORMAT",
    "ROLES",
    "TRANSITION_TEST_PROFILE",
    "AfterEffect",
    "Target",
    "advance",
    "bind",
    "capacity",
    "check_caps",
    "execute",
    "finalize",
    "foundation",
    "guarded",
    "lifecycle",
    "node_ready",
    "owner",
    "preflight",
    "private",
    "runtime",
    "store",
    "successor_owner",
    "time",
    "wait_node",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
