"""Preserve the original bounded networking asset worker and imports."""

import sys
from pathlib import Path

from src.k8s_infrastructure_provider.asset_transport import worker_entry

from .capabilities.network import assets as _implementation
from .capabilities.network.assets import (
    DIRECTORY,
    GATEWAY_CRDS,
    MANAGER,
    OWNER,
    RELEASE_FILE,
    SELECTION_LABEL,
    download,
    download_bounded,
    download_worker,
    json,
    labels,
    ownership_labels,
    render,
    selection,
    subprocess,
    validate_rendered,
    values_configuration,
    verified,
    yaml,
)

__all__ = [
    "DIRECTORY",
    "GATEWAY_CRDS",
    "MANAGER",
    "OWNER",
    "RELEASE_FILE",
    "SELECTION_LABEL",
    "download",
    "download_bounded",
    "download_worker",
    "json",
    "labels",
    "ownership_labels",
    "render",
    "selection",
    "subprocess",
    "validate_rendered",
    "values_configuration",
    "verified",
    "yaml",
]

if __name__ == "__main__":
    worker_entry(lambda: download_worker(Path(sys.argv[1])))
else:
    # Keep the original and relocated imports on the same module state.
    sys.modules[__name__] = _implementation
