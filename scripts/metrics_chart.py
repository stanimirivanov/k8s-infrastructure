"""Validate the metrics chart through its original command."""

import sys

from .capabilities.resource_metrics import chart as _implementation
from .capabilities.resource_metrics.chart import (
    CHART,
    IMAGE,
    ROOT,
    helm,
    main,
    validate,
    validate_rendered,
)

__all__ = [
    "CHART",
    "IMAGE",
    "ROOT",
    "helm",
    "main",
    "validate",
    "validate_rendered",
]

if __name__ == "__main__":
    main()
else:
    # Keep legacy and relocated imports on the same module state.
    sys.modules[__name__] = _implementation
