"""Installed asset operations. Use assets.compat for transitional checkout protocols."""

from . import _compat as compat
from ._argo import render_argo_controllers, shared_argo_apis, workflow_crd_names
from ._database import database_labels, render_database
from ._manifests import (
    DatabaseRelease,
    database_assets,
    delegated_argo_assets,
    network_assets,
    parse_database_asset,
    parse_delegated_asset,
    validate_network_pins,
    verify_network_asset,
    verify_publisher_pin,
)
from ._staging import stage_releases
from ._transport import DownloadError, Failure, failure_evidence, fetch_assets
from ._workflows import download_manifest, validate_manifest, validate_selection

__all__ = [
    "DatabaseRelease",
    "DownloadError",
    "Failure",
    "database_assets",
    "database_labels",
    "delegated_argo_assets",
    "download_manifest",
    "failure_evidence",
    "fetch_assets",
    "stage_releases",
    "network_assets",
    "parse_database_asset",
    "parse_delegated_asset",
    "render_argo_controllers",
    "render_database",
    "shared_argo_apis",
    "validate_manifest",
    "validate_network_pins",
    "validate_selection",
    "verify_network_asset",
    "verify_publisher_pin",
    "workflow_crd_names",
]

# Keep existing named imports working until the pinned callers retire in #305.
AssetWorkerError = compat.AssetWorkerError
CRDS = compat.CRDS
GATEWAY_CRDS = compat.GATEWAY_CRDS
KINDS = compat.KINDS
MANIFEST_MAX_BYTES = compat.MANIFEST_MAX_BYTES
MAX_MANIFEST_BYTES = compat.MAX_MANIFEST_BYTES
NETWORK_MAX_BYTES = compat.NETWORK_MAX_BYTES
SOURCE_PATHS = compat.SOURCE_PATHS
database_worker_output = compat.database_worker_output
network_worker_output = compat.network_worker_output
read_release_declaration = compat.read_release_declaration
worker_entry = compat.worker_entry
write_database_worker = compat.write_database_worker
write_network_worker = compat.write_network_worker
