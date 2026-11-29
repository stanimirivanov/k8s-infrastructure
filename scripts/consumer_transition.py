"""Run retained transitions through the original command."""

import sys

from .providers.local_kind.transition import cli as _implementation
from .providers.local_kind.transition.cli import (
    PREDECESSOR,
    SUCCESSOR,
    SUCCESSORS,
    Target,
    identity,
    main,
    paired,
    preview,
    read,
)

__all__ = [
    "PREDECESSOR",
    "SUCCESSOR",
    "SUCCESSORS",
    "Target",
    "identity",
    "main",
    "paired",
    "preview",
    "read",
]

if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Keep legacy and grouped imports on the same module state.
    sys.modules[__name__] = _implementation
