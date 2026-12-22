"""Read one explicit disposable selection without acquiring a live provider."""

import tomllib
from collections.abc import Callable
from itertools import islice
from pathlib import Path
from typing import Any

import yaml

from .. import records  # noqa: TID252  Use the installed custody rules.
from ._cli import describe
from ._owner import OwnerFiles, validate_incarnation
from ._preflight import assess_creation
from ._profile import (
    Capacity,
    Profiles,
    Target,
    isolated_identity,
    kind_configuration,
    reviewed_profile,
)
from ._releases import release_declarations
from ._runtime import Runtime

_PROFILE = "isolated-network-local"
_IMAGE = (
    "kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f"
)


def _selection(path: Path) -> Target:
    if not path.is_absolute() or path.name != "selection.toml":
        raise ValueError("Use the absolute path to selection.toml.")
    values = tomllib.loads(records.read_private(path, 4096).decode("utf-8"))
    if (
        set(values) != {"version", "profile", "consumer", "docker_context", "https_port"}
        or type(values["version"]) is not int
        or values["version"] != 1
        or values["profile"] != _PROFILE
        or not isinstance(values["consumer"], str)
        or not isinstance(values["docker_context"], str)
    ):
        raise ValueError("Check the version 1 disposable selection fields.")
    return Target(
        values["consumer"], values["docker_context"], path.parent, _PROFILE, values["https_port"]
    )


def _owner(target: Target, profile: dict[str, Any], configuration: dict[str, Any]) -> str:
    target.check_state()
    if not target.directory.exists():
        return "absent"
    expected = {target.path(suffix) for suffix in ("owner.json", "kind.yaml", "kubeconfig")}
    present = set(islice(target.directory.iterdir(), len(expected) + 1))
    if not present:
        return "absent"
    if present != expected:
        raise ValueError("Conflicting or incomplete private state.")
    owner = OwnerFiles(
        target.path, records.read_private, isolated_identity(target, profile), configuration
    ).load()
    validate_incarnation(target.name, owner)
    if (
        owner["phase"] != "ready"
        or not isinstance(owner["endpoint"], str)
        or not owner["endpoint"].startswith(("unix://", "npipe://"))
    ):
        raise ValueError("Inspect the original lifecycle before continuing.")
    return "matching"


def stage_disposable(
    path: Path, root: Path, stage: Callable[[Path, dict[str, Any], dict[str, Any]], dict[str, Any]]
) -> dict[str, Any]:
    """Stage only the matching checkout declarations under the selection lock."""
    try:
        target = _selection(path)
        network, database = release_declarations(root / "clusters/local-kind" / target.profile)
    except (OSError, ValueError, RecursionError):
        raise ValueError(
            "Check the private selection and matching provider release files."
        ) from None
    try:
        with target.mutation():
            return stage(target.state_root / "release-inputs", network, database) | {
                "cluster": target.name
            }
    except (OSError, RuntimeError):
        raise ValueError("Inspect the private selection and staging directory.") from None


def preflight_disposable(
    path: Path,
    root: Path,
    capacity: Capacity,
    command: Callable[[Target, list[str]], str],
    listener: Callable[[Target], None],
) -> dict[str, Any]:
    """Observe a fresh selection without exporting its private Docker endpoint."""

    def unavailable() -> str:
        raise ValueError("Minimal bootstrap is outside disposable preflight")

    try:
        target = _selection(path)
    except (OSError, ValueError, RecursionError):
        raise ValueError(
            "Check the private selection path, permissions and version 1 fields."
        ) from None

    runtime = Runtime(Profiles(root, _IMAGE, capacity, unavailable), command)
    report, _ = assess_creation(target, runtime, listener, locked=False)
    return report


def preview_disposable(path: Path, capacity: Capacity) -> dict[str, Any]:
    """Preview a new sandbox or its matching local owner, never live readiness."""
    try:
        target = _selection(path)
        profile = reviewed_profile(_PROFILE, _IMAGE)
        configuration = kind_configuration(target, profile)
        owner = _owner(target, profile, configuration)
        action = "up" if owner == "absent" else "health"
        return describe(action, target, profile, configuration, capacity) | {"localOwner": owner}
    except (OSError, ValueError, RecursionError, yaml.YAMLError) as error:
        raise ValueError(
            "Check the absolute selection path, private permissions and version 1 fields. "
            "For existing state, inspect the original owner and recovery guide before retrying."
        ) from error
