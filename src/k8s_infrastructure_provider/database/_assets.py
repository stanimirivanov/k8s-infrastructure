"""Verify pinned database assets and render owned infrastructure."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from .. import records  # noqa: TID252  Use the private release store.
from ..assets import (  # noqa: TID252  Use the selected archive.
    DatabaseRelease,
    compat,
    database_assets,
    database_labels,
    render_database,
)
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as profiles  # noqa: TID252  Use the selected archive.
from ..runtime import terminate  # noqa: TID252  Use the selected archive.
from ._pins import STORAGE_CLASS, STORAGE_SETTINGS, release_selection

type Document = dict[str, Any]

DelegationTarget = profiles.DelegationTarget
MINIMAL_PROFILE = profiles.MINIMAL_PROFILE
RELEASE_PATH = Path("clusters/local-kind/isolated-network-local/database/releases.json")
MANAGER = "k8s-infrastructure-database"
CONTROLLERS = (
    "cert-manager-cainjector",
    "cert-manager",
    "cert-manager-webhook",
    "cnpg-controller-manager",
    "barman-cloud",
)


@dataclass(frozen=True)
class Assets:
    """Bind the existing asset renderer and bounded worker to the selected release."""

    root: Path
    release_file: Callable[[], Path] | None = None

    def release_bytes(self) -> bytes:
        """Read the selected declaration once for both validation and worker input."""
        path = self.release_file() if self.release_file else self.root / RELEASE_PATH
        return compat.read_release_declaration(path)

    def selection(self, data: bytes | None = None) -> Document:
        """Require versioned upstream assets and immutable helper images."""
        return release_selection(
            self.release_bytes() if data is None else compat.read_release_declaration(data)
        )

    def download(
        self,
        *,
        release: Document | None = None,
        quiet: bool = False,
        staged: records.ReleaseStore | None = None,
    ) -> dict[str, list[Document]]:
        """Download and verify each asset in the reviewed release."""
        release = (
            self.selection() if release is None else self.selection(json.dumps(release).encode())
        )
        return database_assets(release["assets"], release["images"], quiet=quiet, staged=staged)

    def download_bounded(self, data: bytes, *, timeout: int) -> dict[str, list[Document]]:
        """Verify release assets in a subprocess bounded by `timeout`."""
        return compat.database_worker_output(
            data, root=self.root, timeout=timeout, terminate=terminate
        )

    def labels(self, target: DelegationTarget, release: Document | None = None) -> dict[str, str]:
        """Bind resources to the consumer and reviewed database release."""
        release = self.selection() if release is None else release
        return database_labels(target.consumer, release)

    def render(
        self,
        target: Target,
        assets: dict[str, list[Document]],
        *,
        release: Document | None = None,
        worker_labels: dict[str, str] | None = None,
    ) -> dict[str, list[Document]]:
        """Render owned resources from verified upstream manifests."""
        release = self.selection() if release is None else release
        return render_database(
            assets,
            release=cast(DatabaseRelease, release),
            consumer=target.consumer,
            minimal=target.profile == MINIMAL_PROFILE,
            worker_labels=worker_labels,
        )

    def storage_class(
        self, target: DelegationTarget, *, release: Document | None = None
    ) -> Document:
        """Declare the non-default storage class with Retain semantics."""
        return {
            "apiVersion": "storage.k8s.io/v1",
            "kind": "StorageClass",
            "metadata": {"name": STORAGE_CLASS, "labels": self.labels(target, release)},
            **STORAGE_SETTINGS,
        }

    def download_worker(
        self,
    ) -> None:
        """Read release JSON on stdin and emit verified assets on stdout."""
        compat.write_database_worker(self.selection)
