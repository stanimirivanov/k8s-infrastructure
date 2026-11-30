"""Run the reviewed local-kind profile through the Perfeng pin."""

import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .providers.local_kind.perfeng import (
        CONTEXT,
        PROFILE,
        PROGRESS_INTERVAL,
        ROOT,
        CommandFailure,
        check_nodes,
        commands,
        ensure,
        execute,
        kubeconfig,
        kubectl_denial,
        load_profile,
        main,
        normalize_state_root,
        run,
        subprocess,
        time,
        verify_context,
        verify_local_docker,
    )

# Perfeng's lock reader parses these literal assignments from this file.
NAME = "perfeng-local"
COMMAND_TIMEOUT = 600
ACTIONS = ("up", "ensure", "health", "down")
NODE_IMAGE = (
    "kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f"
)

__all__ = [
    "ACTIONS",
    "COMMAND_TIMEOUT",
    "NAME",
    "NODE_IMAGE",
    "CONTEXT",
    "PROFILE",
    "PROGRESS_INTERVAL",
    "ROOT",
    "CommandFailure",
    "check_nodes",
    "commands",
    "ensure",
    "execute",
    "kubectl_denial",
    "kubeconfig",
    "load_profile",
    "main",
    "normalize_state_root",
    "run",
    "subprocess",
    "time",
    "verify_context",
    "verify_local_docker",
]


def __getattr__(name: str) -> Any:
    """Resolve legacy imports after declaring the pinned selection."""
    if name in __all__:
        from .providers.local_kind import perfeng

        return getattr(perfeng, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    from scripts.providers.local_kind.perfeng import main

    raise SystemExit(main())
