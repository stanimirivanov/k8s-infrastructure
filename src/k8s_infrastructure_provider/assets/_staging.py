"""Publish a complete immutable release set under the caller's private root lock."""

import os
import tempfile
from pathlib import Path
from typing import Any

from .. import records  # noqa: TID252  Use the private record writer.
from ._manifests import (
    MANIFEST_MAX_BYTES,
    NETWORK_MAX_BYTES,
    database_assets,
    network_assets,
    validate_network_pins,
    verify_publisher_pin,
)
from ._transport import fetch_assets

type Document = dict[str, Any]


def _fetch(path: Path, pins: list[Document], limit: int) -> int:
    data = fetch_assets(((pin["url"], pin["sha256"]) for pin in pins), limit=limit)
    for pin, value in zip(pins, data, strict=True):
        records.create_private(path / pin["sha256"], value)
    return sum(map(len, data))


def _verify(path: Path, network: Document, database: Document) -> None:
    store = records.ReleaseStore(path)
    network_assets(
        network["cilium"], network["gateway"], network["ciliumCRDs"], staged=store, quiet=True
    )
    database_assets(database["assets"], database["images"], staged=store, quiet=True)


def stage_releases(directory: Path, network: Document, database: Document) -> Document:
    """Check existing inputs or fetch, admit and atomically publish the reviewed set."""
    validate_network_pins(network["cilium"], network["gateway"], network["ciliumCRDs"])
    chart = [network["cilium"], network["gateway"], *network["ciliumCRDs"]]
    controllers = [pin for name, pin in database["assets"].items() if name != "kind-storage"]
    for pin in controllers:
        verify_publisher_pin(pin)
    published = directory / "sha256"
    transferred = 0
    count = 0
    try:
        records.private(directory.parent, directory=True)
        directory.mkdir(mode=0o700, exist_ok=True)
        records.private(directory, directory=True)
        if os.path.lexists(published):
            _verify(published, network, database)
        else:
            with tempfile.TemporaryDirectory(dir=directory, prefix=".pending-") as name:
                pending = Path(name)
                transferred = _fetch(pending, chart, NETWORK_MAX_BYTES)
                transferred += _fetch(pending, controllers, MANIFEST_MAX_BYTES)
                count = len(chart) + len(controllers)
                _verify(pending, network, database)
                records.sync_directory(pending)
                pending.rename(published)
                records.sync_directory(directory)
    except (OSError, RuntimeError):
        raise ValueError(
            "Check private release-inputs permissions, disk space and interrupted staging."
        ) from None
    return {
        "transfers": count,
        "transferredBytes": transferred,
        "releaseInputs": "verified",
        "remaining": "Stage the kind node image separately. Controller images still require registry access or local availability.",
        "clusterChanged": False,
    }
