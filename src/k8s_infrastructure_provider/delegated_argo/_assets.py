"""Bind the reviewed release inventory to the common asset reader."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..assets import (  # noqa: TID252  Use the selected archive.
    delegated_argo_assets,
    validate_selection,
)
from ..isolated import compat  # noqa: TID252  Use the selected archive.

SELECTION_PATH = Path("clusters/local-kind/isolated-local/addons/argo/releases.json")


def _check_cd(name: str, asset: dict[str, str]) -> None:
    if not isinstance(asset, dict) or not all(isinstance(value, str) for value in asset.values()):
        raise ValueError("Delegated Argo requires official versioned, SHA-256-pinned assets")
    version = asset.get("version", "")
    file = "install.yaml" if name == "argocd-apis" else "namespace-install.yaml"
    url = f"https://raw.githubusercontent.com/argoproj/argo-cd/{version}/manifests/{file}"
    if (
        set(asset) != {"version", "url", "sha256"}
        or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version)
        or asset["url"] != url
        or not re.fullmatch(r"[a-f0-9]{64}", asset["sha256"])
    ):
        raise ValueError("Delegated Argo requires official versioned, SHA-256-pinned assets")


@dataclass(frozen=True)
class Assets:
    """Read the selected checkout's pinned manifests."""

    path: Callable[[], Path]

    def selection(self) -> dict[str, dict[str, str]]:
        """Verify official URLs, digests and the common CD version."""
        value = json.loads(compat.read_bounded(self.path()))
        if not isinstance(value, dict) or set(value) != {"argocd", "argocd-apis", "workflows"}:
            raise ValueError("Unexpected delegated Argo asset inventory")
        for name, asset in value.items():
            if name == "workflows":
                try:
                    validate_selection(asset)
                except ValueError as exc:
                    raise ValueError(
                        "Delegated Argo requires official versioned, SHA-256-pinned assets"
                    ) from exc
            else:
                _check_cd(name, asset)
        if value["argocd"]["version"] != value["argocd-apis"]["version"]:
            raise ValueError("Argo CD controller and API versions must agree")
        return value

    def download_assets(self) -> dict[str, list[dict[str, Any]]]:
        """Stage selected upstream manifests without contacting Kubernetes."""
        return delegated_argo_assets(self.selection())
