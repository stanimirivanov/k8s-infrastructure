"""Run local-kind capacity reconciliation through its original command."""

import sys

from .providers.local_kind.capacity import cli as _implementation
from .providers.local_kind.capacity.cli import (
    READ,
    WRITE,
    configure,
    main,
    observations,
    preflight_workloads,
    preview,
    read_configuration,
    verify_owner,
    wait_allocatable,
)

__all__ = [
    "READ",
    "WRITE",
    "configure",
    "main",
    "observations",
    "preflight_workloads",
    "preview",
    "read_configuration",
    "verify_owner",
    "wait_allocatable",
]

if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Keep legacy and grouped imports on the same module state.
    sys.modules[__name__] = _implementation
