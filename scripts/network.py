"""Run networking through its original module command."""

import sys

from .capabilities.network import cli as _implementation
from .capabilities.network.cli import (
    MINIMAL_PROFILE,
    NETWORK_PROFILES,
    Target,
    configuration,
    download,
    main,
    render,
    selection,
    validate_hostname,
)

__all__ = [
    "MINIMAL_PROFILE",
    "NETWORK_PROFILES",
    "Target",
    "configuration",
    "download",
    "main",
    "render",
    "selection",
    "validate_hostname",
]

if __name__ == "__main__":
    raise SystemExit(main())

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
