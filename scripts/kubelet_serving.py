"""Preserve the original kubelet serving imports."""

import sys

from .capabilities.resource_metrics import serving as _implementation
from .capabilities.resource_metrics.serving import (
    BACKUP,
    CONFIG,
    KubeletLoader,
    approve,
    bootstrap_configuration,
    container_id,
    enable,
    local_kind,
    metrics_certificates,
    unique_mapping,
)

__all__ = [
    "BACKUP",
    "CONFIG",
    "KubeletLoader",
    "approve",
    "bootstrap_configuration",
    "container_id",
    "enable",
    "local_kind",
    "metrics_certificates",
    "unique_mapping",
]

# Keep legacy and relocated imports on the same module state.
sys.modules[__name__] = _implementation
