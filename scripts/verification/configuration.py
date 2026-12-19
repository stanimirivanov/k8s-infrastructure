"""Bind the historical command to the selected checkout's literal pins."""

from pathlib import Path

from src.k8s_infrastructure_provider.configuration import validate

from .. import argocd, local_kind

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    """Report the validated local selections."""
    print(
        validate(
            ROOT,
            node_image=local_kind.NODE_IMAGE,
            name=local_kind.NAME,
            namespace=argocd.NAMESPACE,
            owner=argocd.OWNER,
        )
    )
    return 0
