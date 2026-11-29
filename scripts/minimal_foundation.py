"""Preserve the existing minimal foundation import path."""

import sys

from .providers.local_kind.minimal_demo import foundation as _implementation
from .providers.local_kind.minimal_demo.foundation import (
    CONTROL_PLANE,
    COREDNS,
    PATCH_DIRECTORY,
    PROVISIONER,
    STORAGE_HELPER,
    STORAGE_MANIFEST,
    WORKER_SELECTOR,
    bounded_storage_config,
    kubeadm_configuration,
    prepare_control_plane,
    resources,
)

__all__ = [
    "CONTROL_PLANE",
    "COREDNS",
    "PATCH_DIRECTORY",
    "PROVISIONER",
    "STORAGE_HELPER",
    "STORAGE_MANIFEST",
    "WORKER_SELECTOR",
    "bounded_storage_config",
    "kubeadm_configuration",
    "prepare_control_plane",
    "resources",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
