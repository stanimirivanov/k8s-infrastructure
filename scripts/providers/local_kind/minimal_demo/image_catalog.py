"""Offline role inventories for the pinned minimal-demo phases."""

import yaml

from ....local_kind import ROOT

ROLES = ("control-plane", "worker")
PHASES = ("network", "database", "delegation", "argo")


def expected_images(phase: str) -> dict[str, list[str]]:
    """Read the reviewed inventory without downloading or rendering releases."""
    if phase == "argo":
        from .argo.assets import required_images

        return {"control-plane": [], "worker": sorted(required_images())}
    if phase == "delegation":
        from .delegation.cli import probe_images

        return {"control-plane": [], "worker": sorted(probe_images())}
    catalog = ROOT / "clusters/local-kind/minimal-demo/staging-images.yaml"
    return yaml.safe_load(catalog.read_bytes())[phase]


def verify_rendered_images(phase: str, images: dict[str, list[str]]) -> None:
    """Check that the pinned asset producer still agrees with the offline catalog."""
    if images != expected_images(phase):
        raise ValueError(f"Minimal-demo {phase} image catalog differs from the pinned asset render")
