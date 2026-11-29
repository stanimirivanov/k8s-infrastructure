"""Preserve the original local consumer lifecycle imports."""

import sys

from .providers.local_kind import lifecycle as _implementation
from .providers.local_kind.lifecycle import (
    MINIMAL_PROFILE,
    NETWORK_PROFILES,
    ROOT,
    TRANSITION_TEST_PROFILE,
    Target,
    create,
    down,
    ensure,
    finish_creation,
    health,
    identity,
    load_profile,
    observe,
    owned,
    require_legacy_lifecycle,
    runtime,
    source_identity,
    state,
)

__all__ = [
    "MINIMAL_PROFILE",
    "NETWORK_PROFILES",
    "ROOT",
    "TRANSITION_TEST_PROFILE",
    "Target",
    "create",
    "down",
    "ensure",
    "finish_creation",
    "health",
    "identity",
    "load_profile",
    "observe",
    "owned",
    "require_legacy_lifecycle",
    "runtime",
    "source_identity",
    "state",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
