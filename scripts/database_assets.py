"""Preserve the original bounded database asset worker and imports."""

import sys

from src.k8s_infrastructure_provider.asset_transport import worker_entry

from .capabilities.database import assets as _implementation
from .capabilities.database.assets import (
    CONTROLLERS,
    MANAGER,
    MAX_BYTES,
    MINIMAL_MEMORY,
    RELEASE_FILE,
    RELEASE_PATH,
    STORAGE_CLASS,
    configure_controller,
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
    "MINIMAL_MEMORY",
    "RELEASE_FILE",
    "RELEASE_PATH",
    "STORAGE_CLASS",
    "configure_controller",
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
    worker_entry(download_worker)
else:
    # Keep legacy and relocated imports on the same module state.
    sys.modules[__name__] = _implementation
