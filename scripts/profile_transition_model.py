"""Preserve the original transition identity and model imports."""

import sys

from .providers.local_kind.transition import model as _implementation
from .providers.local_kind.transition.model import (
    FORMAT,
    PHASES,
    PREDECESSOR,
    ROLES,
    STAGES,
    SUCCESSOR,
    SUCCESSORS,
    TRANSITION_TEST_PROFILE,
    Target,
    desired_configuration,
    digest,
    encoded,
    machine,
    paired,
    preview,
    request_successor,
    validate_request,
)

__all__ = [
    "FORMAT",
    "PHASES",
    "PREDECESSOR",
    "ROLES",
    "STAGES",
    "SUCCESSOR",
    "SUCCESSORS",
    "TRANSITION_TEST_PROFILE",
    "Target",
    "desired_configuration",
    "digest",
    "encoded",
    "machine",
    "paired",
    "preview",
    "request_successor",
    "validate_request",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
