"""Fetch and validate pinned Kubernetes capability assets."""

from ._argo import render_argo_controllers, shared_argo_apis
from ._database import database_labels, render_database
from ._manifests import (
    GATEWAY_CRDS,
    MANIFEST_MAX_BYTES,
    NETWORK_MAX_BYTES,
    DatabaseRelease,
    database_assets,
    database_worker_output,
    delegated_argo_assets,
    network_assets,
    network_worker_output,
    parse_database_asset,
    parse_delegated_asset,
    verify_network_asset,
    write_database_worker,
    write_network_worker,
)
from ._publisher import verify_publisher_pin
from ._transport import (
    SOURCE_PATHS,
    AssetWorkerError,
    DownloadError,
    Failure,
    failure_evidence,
    fetch_assets,
    worker_entry,
)
from ._workflows import (
    CRDS,
    KINDS,
    MAX_MANIFEST_BYTES,
    download_manifest,
    validate_manifest,
    validate_selection,
)

__all__ = [
    "AssetWorkerError",
    "CRDS",
    "DatabaseRelease",
    "DownloadError",
    "Failure",
    "GATEWAY_CRDS",
    "KINDS",
    "MANIFEST_MAX_BYTES",
    "MAX_MANIFEST_BYTES",
    "NETWORK_MAX_BYTES",
    "SOURCE_PATHS",
    "database_assets",
    "database_labels",
    "database_worker_output",
    "delegated_argo_assets",
    "download_manifest",
    "failure_evidence",
    "fetch_assets",
    "network_assets",
    "network_worker_output",
    "parse_database_asset",
    "parse_delegated_asset",
    "render_argo_controllers",
    "render_database",
    "shared_argo_apis",
    "validate_manifest",
    "validate_selection",
    "verify_network_asset",
    "verify_publisher_pin",
    "worker_entry",
    "write_database_worker",
    "write_network_worker",
]
