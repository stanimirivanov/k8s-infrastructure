"""Run the disposable drill through the original command."""

import sys

from .providers.local_kind.transition import drill as _implementation
from .providers.local_kind.transition.drill import (
    CHECKPOINTS,
    PREDECESSOR,
    ROLES,
    SUCCESSOR,
    SUCCESSORS,
    Target,
    identity,
    interrupt,
    main,
    paired,
    preview,
    store,
    transition_preview,
    validate_request,
)

__all__ = [
    "CHECKPOINTS",
    "PREDECESSOR",
    "ROLES",
    "SUCCESSOR",
    "SUCCESSORS",
    "Target",
    "identity",
    "interrupt",
    "main",
    "paired",
    "preview",
    "store",
    "transition_preview",
    "validate_request",
]

if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Keep legacy and grouped imports on the same module state.
    sys.modules[__name__] = _implementation
