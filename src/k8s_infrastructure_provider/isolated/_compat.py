"""Retain the provider imports used by consumer archives and adjacent capabilities."""

from ._lifecycle import require_legacy_lifecycle
from ._profile import (
    LABEL,
    MINIMAL_PROFILE,
    NETWORK_PROFILES,
    PROFILES,
    TRANSITION_TEST_PROFILE,
    DelegationTarget,
    validate_consumer,
)
from ._runtime import NODE_FORMAT, deadline, registered_operation
from ._state import read_bounded

__all__ = [
    "require_legacy_lifecycle",
    "LABEL",
    "PROFILES",
    "MINIMAL_PROFILE",
    "NETWORK_PROFILES",
    "TRANSITION_TEST_PROFILE",
    "DelegationTarget",
    "validate_consumer",
    "deadline",
    "registered_operation",
    "NODE_FORMAT",
    "read_bounded",
]
