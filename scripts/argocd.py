"""Run the reviewed Argo CD bootstrap through the Perfeng pin."""

from typing import TYPE_CHECKING, Any

from . import argocd_status as argocd_status
from . import local_kind as local_kind

if TYPE_CHECKING:
    from .capabilities.argo_cd.bootstrap import (
        BOOTSTRAP,
        LEGACY_OWNER,
        ROOT,
        apply_command,
        argocd_version,
        commands,
        execute,
        kubectl,
        load_yaml,
        main,
        namespace_command,
        validate_configuration,
        validate_live_namespace,
        validate_namespace,
    )

# Perfeng's lock reader parses these literal assignments from this file.
NAMESPACE = "argocd"
OWNER = "k8s-infrastructure"
ACTIONS = ("validate", "bootstrap", "health")

__all__ = [
    "ACTIONS",
    "BOOTSTRAP",
    "LEGACY_OWNER",
    "NAMESPACE",
    "OWNER",
    "ROOT",
    "apply_command",
    "argocd_status",
    "argocd_version",
    "commands",
    "execute",
    "kubectl",
    "load_yaml",
    "local_kind",
    "main",
    "namespace_command",
    "validate_configuration",
    "validate_live_namespace",
    "validate_namespace",
]


def __getattr__(name: str) -> Any:
    """Resolve legacy imports after declaring the pinned selection."""
    if name in __all__:
        from .capabilities.argo_cd import bootstrap

        return getattr(bootstrap, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    from .capabilities.argo_cd.bootstrap import main

    raise SystemExit(main())
