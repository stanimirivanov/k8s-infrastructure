"""Preserve the original local consumer profile imports."""

import sys

from .providers.local_kind import profile as _implementation
from .providers.local_kind.profile import (
    LABEL,
    MINIMAL_PROFILE,
    NETWORK_PROFILES,
    NODE_IMAGE,
    PROFILE,
    PROFILES,
    ROOT,
    TRANSITION_TEST_PROFILE,
    Target,
    configuration,
    identity,
    load_profile,
    normalize_state_root,
)

__all__ = [
    "LABEL",
    "MINIMAL_PROFILE",
    "NETWORK_PROFILES",
    "NODE_IMAGE",
    "PROFILE",
    "PROFILES",
    "ROOT",
    "TRANSITION_TEST_PROFILE",
    "Target",
    "configuration",
    "identity",
    "load_profile",
    "normalize_state_root",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
