"""Compose installed host observation separately from offline argument dispatch."""

import os
import subprocess  # noqa: S404  Classify bounded probe errors.
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import cli
from .isolated import Target, preflight_disposable
from .runtime import checked_output


def _command(target: Target, args: list[str]) -> str:
    env = {
        key: os.environ[key]
        for key in ("HOME", "PATH", "DOCKER_CONFIG", "XDG_RUNTIME_DIR")
        if key in os.environ
    }
    env.update(
        DOCKER_CONTEXT=target.docker_context,
        KIND_EXPERIMENTAL_PROVIDER="docker",
        KUBECONFIG=os.devnull,
    )
    try:
        return checked_output(args, Path("/"), env=env, timeout=8, limit=1024**2).decode().strip()
    except subprocess.SubprocessError:
        raise ValueError("Local probe failed") from None


def _preflight(selection: Path, root: Path) -> dict[str, Any]:
    from .capacity import policy
    from .network import listener_available

    return preflight_disposable(selection, root, policy, _command, listener_available)


def _stage(selection: Path, root: Path) -> dict[str, Any]:
    from .assets import stage_releases
    from .isolated import stage_disposable

    return stage_disposable(selection, root, stage_releases)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the same command through the console script or python -m."""
    return cli.main(argv, preflight=_preflight, stage=_stage)


if __name__ == "__main__":
    raise SystemExit(main())
