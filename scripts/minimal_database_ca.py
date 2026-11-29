"""Preserve the original minimal-demo CA probe imports."""

import sys

from .providers.local_kind.minimal_demo.database import ca as _implementation
from .providers.local_kind.minimal_demo.database.ca import (
    INJECT_APISERVER_CA,
    LABEL,
    MINIMAL_PROFILE,
    Target,
    consumer_runtime,
    kube,
    probe_ca_injection,
)

__all__ = [
    "INJECT_APISERVER_CA",
    "LABEL",
    "MINIMAL_PROFILE",
    "Target",
    "consumer_runtime",
    "kube",
    "probe_ca_injection",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
