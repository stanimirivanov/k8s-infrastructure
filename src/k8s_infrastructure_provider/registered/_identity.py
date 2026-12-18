"""Bind a confirmed apply to one state resource, private kubeconfig and live UID."""

import os
import subprocess  # noqa: S404  Redact command failures.
from pathlib import Path
from typing import BinaryIO

from ..runtime import checked_output  # noqa: TID252  Use the selected provider runner.
from ._files import Refusal, locked, mapping, occupied, private, read_receipt, write_receipt
from ._plan_policy import PROVIDER, Record, require
from ._plans import Selection
from ._policy import config_identity, encoded
from ._registry import paths
from ._review import live_uid
from ._tofu import Native


def vacant(selection: Selection) -> None:
    """Check all sidecars and both Docker selectors under the target lock."""
    row = selection.row
    require(
        not any(occupied(path) for path in paths(row) - {Path(row["lock"])}),
        "A create plan requires vacant state, kubeconfig and backend sidecar paths.",
    )
    absent(row, selection.profile, "The reserved kind name is already in use.")


def absent(row: Record, profile: str, reason: str) -> None:
    """Check both exact names and labels, including stopped nodes."""
    cluster = row["clusterName"]
    roles = (
        "control-plane|worker|worker2"
        if profile == "kind-perfeng-checkout"
        else "control-plane|worker"
    )
    for selector in (f"label=io.x-k8s.kind.cluster={cluster}", f"name=^/{cluster}-({roles})$"):
        result = checked_output(
            [
                "docker",
                "--host",
                row["dockerHost"],
                "ps",
                "-a",
                "--filter",
                selector,
                "--format",
                "{{.Names}}",
            ],
            Path.cwd(),
            env={"PATH": os.environ["PATH"]},
            timeout=15,
            limit=65536,
        )
        require(not result.strip(), reason)


def kubectl(
    row: Record,
    home: Path,
    *args: str,
    config: Path | None = None,
    timeout: int = 15,
    stdin: BinaryIO | None = None,
) -> bytes:
    """Always select the dedicated kubeconfig and context."""
    return checked_output(
        [
            "kubectl",
            "--kubeconfig",
            str(config or row["kubeconfig"]),
            "--context",
            row["context"],
            *args,
        ],
        home,
        env={"PATH": os.environ["PATH"], "HOME": str(home)},
        timeout=timeout,
        stdin=stdin,
        limit=16777216,
    )


def _attributes(row: Record) -> Record:
    (resource,) = read_receipt(Path(row["state"]))["resources"]
    (instance,) = resource["instances"]
    attributes = instance["attributes"]
    require(
        resource["mode"] == "managed"
        and resource["type"] == "kind_cluster"
        and resource["name"] == "baseline"
        and resource.get("module") is None
        and resource["provider"] == f'provider["{PROVIDER}"]'
        and instance.get("index_key") is None
        and instance.get("deposed") is None
        and attributes["name"] == row["clusterName"]
        and isinstance(attributes["kubeconfig"], str)
        and attributes["kubeconfig"],
        "The registered state must contain only the expected baseline kind cluster.",
    )
    return dict(attributes)


def _check_config(row: Record, home: Path, config: Path) -> None:
    attributes = _attributes(row)
    original = home / "state-config"
    write_receipt(original, attributes["kubeconfig"].encode())
    try:
        identities = [
            config_identity(
                mapping(
                    kubectl(
                        row, home, "config", "view", "--minify", "--raw", "-o", "json", config=path
                    )
                ),
                row["context"],
            )
            for path in (original, config)
        ]
        if identities[0] == identities[1] and identities[0]["server"] == attributes["endpoint"]:
            return
    except (KeyError, ValueError, TypeError, subprocess.SubprocessError):
        pass
    finally:
        original.unlink(missing_ok=True)
    raise Refusal(
        "The dedicated kubeconfig context, endpoint or CA differs from the registered state."
    )


def managed(row: Record, home: Path, expected: str) -> str:
    """Compare the dedicated kubeconfig to the sole state resource before contacting the API."""
    config = Path(row["kubeconfig"])
    private(config)
    _check_config(row, home, config)
    return live_uid(config, row["context"], home, expected=expected)


def observe(native: Native, expected: str) -> str:
    """Validate the endpoint and CA before publishing or using a client configuration."""
    row = native.plan.selected.row
    config = Path(row["kubeconfig"])
    native.plan.selected.daemon()
    if not occupied(config):
        require(
            not expected and not occupied(native.plan.folder / "identity-observed.json"),
            "The registered kubeconfig is missing.",
        )
        data = checked_output(
            ["kind", "get", "kubeconfig", "--name", row["clusterName"]],
            native.home,
            env=native.env,
            timeout=30,
            limit=1048576,
        )
        temporary = native.home / "export"
        write_receipt(temporary, data)
        _check_config(row, native.home, temporary)
        write_receipt(config, data)
    return managed(row, native.home, expected)


def identify(native: Native, applied: Record) -> str:
    """Publish observation before recording the UID, allowing confirmed resume."""
    selection = native.plan.selected
    row = selection.row
    expected = row.get("kubeSystemUid", "")
    uid = observe(native, expected)
    observation = native.plan.folder / "identity-observed.json"
    data = applied | {"kubeSystemUid": uid}
    if occupied(observation):
        require(
            read_receipt(observation) == data,
            "The observed live identity differs from the original apply evidence.",
        )
    else:
        require(not expected, "The original UID observation is missing.")
        write_receipt(observation, encoded(data))
    if not expected:
        with locked(
            selection.registration.parent.parent / ".registry.lock", "registration directory"
        ):
            require(
                read_receipt(selection.registration) == row,
                "The registration changed before the live UID could be recorded.",
            )
            write_receipt(selection.registration, encoded(row | {"kubeSystemUid": uid}))
    return uid
