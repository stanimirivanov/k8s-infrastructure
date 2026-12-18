"""Bind stopped observations, durable intent and the first start to one immutable ID."""

import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..runtime import phase, records  # noqa: TID252  Use this provider revision.
from ._protocol import INSPECT, node_arguments


def write_receipt(path: Path, value: dict[str, Any], *, exclusive: bool = False) -> None:
    """Flush evidence before start; atomic replacement never truncates prior evidence."""
    if exclusive:
        with path.open("x", encoding="utf-8") as stream:
            path.chmod(0o600)
            json.dump(value, stream)
            stream.flush()
            os.fsync(stream.fileno())
    else:
        temporary = path.with_suffix(".pending")
        write_receipt(temporary, value, exclusive=True)
        os.replace(temporary, path)
    records.sync_directory(path.parent)


def _verify(observed: object, receipt: dict[str, Any], create: list[str], image: str) -> None:
    node = receipt["caps"]
    ports = {}
    for arg in create:
        if arg.startswith("--publish="):
            _, host_port, port = arg.split(":")
            ports[port] = [{"HostIp": "127.0.0.1", "HostPort": host_port}]
    if not isinstance(observed, dict) or observed.get("ports") != ports:
        raise ValueError("Stopped node listener differs from the reviewed loopback mapping")
    expected = {
        "ports": ports,
        "id": receipt["id"],
        "name": "/" + receipt["name"],
        "cluster": receipt["target"],
        "role": node["role"],
        "image": image,
        "memory": node["memoryBytes"],
        "swap": node["memoryBytes"],
        "cpu": node["cpus"] * 10**9,
        "pids": 2048,
        "running": False,
        "startedAt": "0001-01-01T00:00:00Z",
        "restartCount": 0,
    }
    if records.encoded(observed) != records.encoded(expected):
        raise ValueError("Stopped node identity or creation limits mismatch; start refused")


def create_node(
    args: list[str], selection: dict[str, Any], invoke: Callable[[list[str]], str]
) -> str:
    """Create, verify and start one node via the supplied context-bound Docker runner.

    Return the immutable ID. A failed operation retains its last durable phase
    and cannot be retried under the same claim.
    """
    with phase("adapter-protocol", "unsupported-capability"):
        name, create = node_arguments(args, selection)
    directory = Path(selection["journalDirectory"])
    node = selection["nodes"][name]
    base = {
        "target": selection["target"],
        "nonce": selection["nonce"],
        "name": name,
        "role": node["role"],
        "caps": node,
    }
    write_receipt(
        directory / f"{name}.claim", {**base, "phase": "create-requested"}, exclusive=True
    )
    with phase("docker-create", "dependency-failure"):
        container_id = invoke(create).strip()
    if not re.fullmatch(r"[a-f0-9]{64}", container_id):
        raise ValueError("Creation returned no immutable identity; retain claim for diagnosis")
    path = directory / f"{name}.json"
    receipt = {**base, "id": container_id, "phase": "created"}
    write_receipt(path, receipt, exclusive=True)
    with phase("docker-inspect", "dependency-failure"):
        observed = json.loads(invoke(["inspect", "--format", INSPECT, container_id]))
    _verify(observed, receipt, create, selection["image"])
    receipt.update(beforeStart=observed, phase="prestart-verified", startRequestedAt=time.time_ns())
    write_receipt(path, receipt)
    with phase("docker-start", "dependency-failure"):
        invoke(["start", container_id])
    receipt.update(phase="started", startCompletedAt=time.time_ns())
    write_receipt(path, receipt)
    return container_id
