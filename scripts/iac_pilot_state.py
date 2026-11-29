"""Preserve the original laptop OpenTofu rehearsal state imports."""

import sys

from .providers.local_kind.iac_pilot import state as _implementation
from .providers.local_kind.iac_pilot.state import (
    DOCKER_ENDPOINT,
    NAME,
    PACKAGE_DIGEST,
    Target,
    check_path,
    digest,
    encoded,
    fingerprint,
    mapping,
    private_directory,
    read_file,
    store,
    uid,
)

__all__ = [
    "DOCKER_ENDPOINT",
    "NAME",
    "PACKAGE_DIGEST",
    "Target",
    "check_path",
    "digest",
    "encoded",
    "fingerprint",
    "mapping",
    "private_directory",
    "read_file",
    "store",
    "uid",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
