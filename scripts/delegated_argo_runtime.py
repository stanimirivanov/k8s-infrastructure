"""Preserve the original delegated Argo runtime imports."""

import sys

from .capabilities.delegated_argo import runtime as _implementation
from .capabilities.delegated_argo.runtime import (
    FIELD_MANAGER,
    LABEL,
    NETWORK_PROFILES,
    Delegation,
    Target,
    apply,
    consumer_lifecycle,
    consumer_runtime,
    contains,
    download_assets,
    fingerprint,
    health,
    inventory,
    kube,
    namespaces_delegated,
    observe,
    read_resources,
    reference,
    remove,
    render,
    selection,
    verify_admission,
    verify_ownership,
    verify_security,
    write,
)

__all__ = [
    "FIELD_MANAGER",
    "LABEL",
    "NETWORK_PROFILES",
    "Delegation",
    "Target",
    "apply",
    "consumer_lifecycle",
    "consumer_runtime",
    "contains",
    "download_assets",
    "fingerprint",
    "health",
    "inventory",
    "kube",
    "namespaces_delegated",
    "observe",
    "read_resources",
    "reference",
    "remove",
    "render",
    "selection",
    "verify_admission",
    "verify_ownership",
    "verify_security",
    "write",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
