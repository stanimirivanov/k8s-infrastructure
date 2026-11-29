"""Run delegated Argo through its original module command."""

import sys

from .capabilities.delegated_argo import cli as _implementation
from .capabilities.delegated_argo.cli import (
    PROFILES,
    Target,
    download_assets,
    load_delegation,
    main,
    selection,
)

__all__ = [
    "PROFILES",
    "Target",
    "download_assets",
    "load_delegation",
    "main",
    "selection",
]

if __name__ == "__main__":
    raise SystemExit(main())

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
