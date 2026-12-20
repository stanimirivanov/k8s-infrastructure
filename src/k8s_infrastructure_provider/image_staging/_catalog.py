"""Offline role inventories for the pinned minimal-demo phases."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..cold_start import compat as cold  # noqa: TID252  Use the selected archive.

ROLES = ("control-plane", "worker")
PHASES = ("network", "database", "delegation", "argo")
REFERENCE = re.compile(
    r"[a-z0-9][a-z0-9.-]*\.[a-z0-9.-]+/"
    r"[a-z0-9]+(?:[._/-][a-z0-9]+)*:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
    r"@sha256:[a-f0-9]{64}"
)


type Images = dict[str, list[str]]


@dataclass(frozen=True)
class Catalog:
    """Resolve the selected release inventories without running producers."""

    root: Path
    argo: Callable[[], tuple[str, ...]]
    delegation: Callable[[], tuple[str, ...]]

    def expected_images(self, phase: str) -> Images:
        """Read only the requested phase from its original source."""
        if phase in {"argo", "delegation"}:
            worker = self.argo if phase == "argo" else self.delegation
            return {"control-plane": [], "worker": sorted(worker())}
        catalog = self.root / "clusters/local-kind/minimal-demo/staging-images.yaml"
        images: Images = yaml.safe_load(catalog.read_bytes())[phase]
        return images

    def verify_rendered_images(self, phase: str, images: Images) -> None:
        """Check that the pinned asset producer agrees with the offline catalog."""
        if images != self.expected_images(phase):
            raise ValueError(
                f"Minimal-demo {phase} image catalog differs from the pinned asset render"
            )

    def inventory(self, path: Path, phase: str) -> dict[str, list[str]]:
        """Read the exact role-indexed inventory provided for review."""
        with failure.phase("phase-inventory", "invalid-inventory"):
            value = cold.preparation.private_json(path, limit=8192)
            if (
                phase not in PHASES
                or not isinstance(value, dict)
                or set(value) != set(ROLES)
                or any(not isinstance(refs, list) or len(refs) > 16 for refs in value.values())
            ):
                raise ValueError("Unexpected qualification image inventory or node placement")
            for refs in value.values():
                if any(
                    not isinstance(ref, str) or len(ref) > 256 or not REFERENCE.fullmatch(ref)
                    for ref in refs
                ):
                    raise failure.Failure(
                        {"phase": "phase-inventory", "category": "unreviewed-image-digest"}
                    )
                if len(set(refs)) != len(refs):
                    raise ValueError("Repeated qualification image reference")
            images = {role: sorted(refs) for role, refs in value.items()}
            if images != self.expected_images(phase):
                raise failure.Failure(
                    {"phase": "phase-inventory", "category": "unreviewed-image-digest"}
                )
            return images
