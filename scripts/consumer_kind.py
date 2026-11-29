"""Run isolated kind through its original consumer command."""

import sys

from .providers.local_kind import cli as _implementation
from .providers.local_kind.cli import (
    MINIMAL_PROFILE,
    POLICY,
    PROFILES,
    TRANSITION_TEST_PROFILE,
    Target,
    configuration,
    envelope,
    lifecycle,
    load_profile,
    main,
    preview,
)

__all__ = [
    "MINIMAL_PROFILE",
    "POLICY",
    "PROFILES",
    "TRANSITION_TEST_PROFILE",
    "Target",
    "configuration",
    "envelope",
    "lifecycle",
    "load_profile",
    "main",
    "preview",
]

if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Keep legacy and grouped imports on the same module state.
    sys.modules[__name__] = _implementation
