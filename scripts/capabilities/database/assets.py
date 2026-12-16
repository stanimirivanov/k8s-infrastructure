"""Verify pinned database assets and render owned infrastructure."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import yaml as yaml

from src.k8s_infrastructure_provider.assets import (
    MANIFEST_MAX_BYTES,
    DatabaseRelease,
    database_assets,
    database_labels,
    database_worker_output,
    parse_database_asset,
    read_release_declaration,
    render_database,
    write_database_worker,
)

from ...local_kind import ROOT
from ...providers.local_kind.profile import MINIMAL_PROFILE, DelegationTarget, Target
from ...runtime.processes import terminate
from .pins import STORAGE_CLASS, STORAGE_SETTINGS, release_selection

RELEASE_PATH = Path("clusters/local-kind/isolated-network-local/database/releases.json")
RELEASE_FILE = ROOT / RELEASE_PATH
MANAGER = "k8s-infrastructure-database"
MAX_BYTES = MANIFEST_MAX_BYTES
CONTROLLERS = (
    "cert-manager-cainjector",
    "cert-manager",
    "cert-manager-webhook",
    "cnpg-controller-manager",
    "barman-cloud",
)


def selection(data: bytes | None = None) -> dict:
    """Require versioned upstream assets and immutable helper images."""
    return release_selection(read_release_declaration(RELEASE_FILE if data is None else data))


def parse(data: bytes, asset: dict) -> list[dict]:
    """Parse a database asset whose reviewed digest must match."""
    return parse_database_asset(data, asset)


def download(*, release: dict | None = None, quiet: bool = False) -> dict[str, list[dict]]:
    """Download and verify each asset in the reviewed release."""
    release = selection() if release is None else selection(json.dumps(release).encode())
    return database_assets(release["assets"], release["images"], quiet=quiet)


def download_bounded(data: bytes, *, timeout: int) -> dict[str, list[dict]]:
    """Verify release assets in a subprocess bounded by `timeout`."""
    return database_worker_output(data, root=ROOT, timeout=timeout, terminate=terminate)


def labels(target: DelegationTarget, release: dict | None = None) -> dict[str, str]:
    release = selection() if release is None else release
    return database_labels(target.consumer, release)


def render(
    target: Target,
    assets: dict[str, list[dict]],
    *,
    release: dict | None = None,
    worker_labels: dict[str, str] | None = None,
) -> dict[str, list[dict]]:
    """Render owned resources from verified upstream manifests."""
    release = selection() if release is None else release
    return render_database(
        assets,
        release=cast(DatabaseRelease, release),
        consumer=target.consumer,
        minimal=target.profile == MINIMAL_PROFILE,
        worker_labels=worker_labels,
    )


def storage_class(target: DelegationTarget, *, release: dict | None = None) -> dict:
    """Declare the non-default storage class with Retain semantics."""
    return {
        "apiVersion": "storage.k8s.io/v1",
        "kind": "StorageClass",
        "metadata": {"name": STORAGE_CLASS, "labels": labels(target, release)},
        **STORAGE_SETTINGS,
    }


def download_worker() -> None:
    """Read release JSON on stdin and emit verified assets on stdout."""
    write_database_worker(selection)
