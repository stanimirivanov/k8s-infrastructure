"""Run the laptop OpenTofu rehearsal through its original module command."""

import sys

from .providers.local_kind.iac_pilot import cli as _implementation
from .providers.local_kind.iac_pilot.cli import (
    ACTIONS,
    NAME,
    PROFILES,
    RETAINED_ACTIONS,
    Rehearsal,
    Runtime,
    Target,
    main,
    require,
)

__all__ = [
    "ACTIONS",
    "NAME",
    "PROFILES",
    "RETAINED_ACTIONS",
    "Rehearsal",
    "Runtime",
    "Target",
    "main",
    "require",
]

if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Keep legacy and grouped imports on the same module state.
    sys.modules[__name__] = _implementation
