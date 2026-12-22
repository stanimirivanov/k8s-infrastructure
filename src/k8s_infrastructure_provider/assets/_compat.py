"""Compatibility names for reviewed checkout callers pending migration."""

from pathlib import Path

from ._argo import WORKFLOW_CRDS as CRDS
from ._manifests import GATEWAY_CRDS, MANIFEST_MAX_BYTES, NETWORK_MAX_BYTES
from ._transport import AssetWorkerError
from ._workers import (
    database_worker_output,
    network_worker_output,
    read_release_declaration,
    worker_entry,
    write_database_worker,
    write_network_worker,
)
from ._workflows import KINDS

MAX_MANIFEST_BYTES = MANIFEST_MAX_BYTES

# Historical staging tuple for callers pinned to the assets interface.
# Runtime discovery belongs to sources.source_paths.
SOURCE_PATHS: tuple[Path, ...] = (
    Path("src/__init__.py"),
    Path("src/k8s_infrastructure_provider/__init__.py"),
    Path("src/k8s_infrastructure_provider/_readiness.py"),
    Path("src/k8s_infrastructure_provider/_objects.py"),
    Path("src/k8s_infrastructure_provider/sources/__init__.py"),
    Path("src/k8s_infrastructure_provider/sources/_archive.py"),
    Path("src/k8s_infrastructure_provider/py.typed"),
    Path("src/k8s_infrastructure_qualification/__init__.py"),
    Path("src/k8s_infrastructure_qualification/_jobs.py"),
    Path("src/k8s_infrastructure_qualification/py.typed"),
    Path("src/k8s_infrastructure_provider/assets/__init__.py"),
    Path("src/k8s_infrastructure_provider/assets/_compat.py"),
    Path("src/k8s_infrastructure_provider/assets/_workers.py"),
    Path("src/k8s_infrastructure_provider/assets/_argo.py"),
    Path("src/k8s_infrastructure_provider/assets/_kustomize.py"),
    Path("src/k8s_infrastructure_provider/assets/argo/base/kustomization.yaml"),
    Path("src/k8s_infrastructure_provider/assets/argo/minimal.yaml"),
    Path("src/k8s_infrastructure_provider/assets/_database.py"),
    Path("src/k8s_infrastructure_provider/assets/database/base/kustomization.yaml"),
    Path("src/k8s_infrastructure_provider/assets/database/minimal.yaml"),
    Path("src/k8s_infrastructure_provider/assets/database/checkout.yaml"),
    Path("src/k8s_infrastructure_provider/assets/_manifests.py"),
    Path("src/k8s_infrastructure_provider/assets/_staging.py"),
    Path("src/k8s_infrastructure_provider/records/__init__.py"),
    Path("src/k8s_infrastructure_provider/records/_codec.py"),
    Path("src/k8s_infrastructure_provider/records/_private.py"),
    Path("src/k8s_infrastructure_provider/records/_releases.py"),
    Path("src/k8s_infrastructure_provider/assets/_publisher.py"),
    Path("src/k8s_infrastructure_provider/assets/cnpg-1.30.1.sig"),
    Path("src/k8s_infrastructure_provider/assets/kind-storage.yaml"),
    Path("src/k8s_infrastructure_provider/assets/_transport.py"),
    Path("src/k8s_infrastructure_provider/assets/_workflows.py"),
)

__all__ = [
    "AssetWorkerError",
    "CRDS",
    "GATEWAY_CRDS",
    "KINDS",
    "MANIFEST_MAX_BYTES",
    "MAX_MANIFEST_BYTES",
    "NETWORK_MAX_BYTES",
    "SOURCE_PATHS",
    "database_worker_output",
    "network_worker_output",
    "read_release_declaration",
    "worker_entry",
    "write_database_worker",
    "write_network_worker",
]
