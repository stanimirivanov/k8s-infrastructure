"""Run resource metrics through its original module command."""

import sys

from .capabilities.resource_metrics import cli as _implementation
from .capabilities.resource_metrics.cli import (
    NAME,
    NODE_NAMES,
    ROOT,
    csr_nodes,
    datetime,
    document,
    execute,
    identities,
    inventory,
    kubelet_serving,
    local_kind,
    main,
    metrics_certificates,
    validate_health,
    window_seconds,
)

__all__ = [
    "NAME",
    "NODE_NAMES",
    "ROOT",
    "csr_nodes",
    "datetime",
    "document",
    "execute",
    "identities",
    "inventory",
    "kubelet_serving",
    "local_kind",
    "main",
    "metrics_certificates",
    "validate_health",
    "window_seconds",
]

if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Keep legacy and relocated imports on the same module state.
    sys.modules[__name__] = _implementation
