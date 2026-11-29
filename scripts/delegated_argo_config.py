"""Preserve the original delegated Argo configuration imports."""

import sys

from .capabilities.delegated_argo import config as _implementation
from .capabilities.delegated_argo.config import (
    LABEL,
    MAX_BYTES,
    OWNER,
    ROOT,
    SELECTION,
    SELECTION_PATH,
    Delegation,
    Target,
    download_assets,
    labels,
    load_delegation,
    parse_asset,
    read_bounded,
    selection,
    urlopen,
)

__all__ = [
    "LABEL",
    "MAX_BYTES",
    "OWNER",
    "ROOT",
    "SELECTION",
    "SELECTION_PATH",
    "Delegation",
    "Target",
    "download_assets",
    "labels",
    "load_delegation",
    "parse_asset",
    "read_bounded",
    "selection",
    "urlopen",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
