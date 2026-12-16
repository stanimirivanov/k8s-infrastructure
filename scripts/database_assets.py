"""Preserve the original bounded database asset worker and imports."""

import sys

from src.k8s_infrastructure_provider.assets import compat

from .capabilities.database import assets as _implementation
from .capabilities.database.assets import (
    CONTROLLERS,
    MANAGER,
    MAX_BYTES,
    RELEASE_FILE,
    RELEASE_PATH,
    STORAGE_CLASS,
    download,
    download_bounded,
    download_worker,
    json,
    labels,
    parse,
    render,
    selection,
    storage_class,
    yaml,
)

__all__ = [
    "CONTROLLERS",
    "MANAGER",
    "MAX_BYTES",
    "RELEASE_FILE",
    "RELEASE_PATH",
    "STORAGE_CLASS",
    "download",
    "download_bounded",
    "download_worker",
    "json",
    "labels",
    "parse",
    "render",
    "selection",
    "storage_class",
    "yaml",
]

if __name__ == "__main__":
    compat.worker_entry(download_worker)
else:
    # Keep legacy and relocated imports on the same module state.
    sys.modules[__name__] = _implementation
