"""Bind the historical pilot command to the selected package."""

from src.k8s_infrastructure_provider import pilot
from src.k8s_infrastructure_provider.cli import rehearsal

from .... import argocd, local_kind
from .runtime import Runtime as Runtime

ACTIONS = rehearsal.ACTIONS
PROFILES = rehearsal.PROFILES
RETAINED_ACTIONS = rehearsal.RETAINED_ACTIONS
NAME = pilot.compat.NAME
Target = pilot.compat.Target
Rehearsal = pilot.compat.Rehearsal
require = pilot.compat.require


def main(argv: list[str] | None = None) -> int:
    """Supply the selected checkout dependencies without selecting a target."""
    return pilot.main(argv, provider=local_kind.ROOT, argo=argocd, runner=local_kind.run)
