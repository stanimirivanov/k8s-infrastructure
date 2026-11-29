"""Preserve the original networking TLS imports."""

import sys

from .capabilities.network import tls as _implementation
from .capabilities.network.tls import (
    fixture_certificate,
    rejection,
    request,
    validate_hostname,
    wrong_host_rejection,
)

__all__ = [
    "fixture_certificate",
    "rejection",
    "request",
    "validate_hostname",
    "wrong_host_rejection",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
