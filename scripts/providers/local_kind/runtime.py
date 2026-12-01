"""Bound Docker and kind access on isolated consumer targets."""

from __future__ import annotations

import json
import os
import re
import signal
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event
from types import FrameType
from typing import Any

import yaml

from ...local_kind import COMMAND_TIMEOUT, CommandFailure, run
from .capacity.policy import verify_allocatable
from .profile import LABEL, DelegationTarget, Target, load_profile
from .state import read_bounded

# Limit inspection to identity and resource metadata.
NODE_FORMAT = (
    '{"id":{{json .Id}},"name":{{json .Name}},'
    '"cluster":{{json (index .Config.Labels "io.x-k8s.kind.cluster")}},'
    '"role":{{json (index .Config.Labels "io.x-k8s.kind.role")}},'
    '"memory":{{json .HostConfig.Memory}},"swap":{{json .HostConfig.MemorySwap}},"cpu":{{json .HostConfig.NanoCpus}},'
    '"pids":{{json .HostConfig.PidsLimit}},"image":{{json .Config.Image}},'
    '"ports":{{json .HostConfig.PortBindings}}}'
)


_DEADLINE: ContextVar[float | None] = ContextVar("consumer_operation_deadline", default=None)

_REGISTERED_OPERATION: ContextVar[tuple[int, Event] | None] = ContextVar(
    "registered_kind_operation", default=None
)


@contextmanager
def registered_operation(lock: int, cancelled: Event) -> Iterator[None]:
    """Bind the inherited lock and SIGTERM cancellation to target commands."""
    try:
        lock_mode = os.fstat(lock).st_mode
    except OSError:
        raise ValueError("Registered target lock descriptor is unavailable") from None
    if not stat.S_ISREG(lock_mode):
        raise ValueError("Registered target lock descriptor must be a regular file")

    def cancel(_signal: int, _frame: FrameType | None) -> None:
        # A watchdog and its runtime wrapper can both forward SIGTERM.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        cancelled.set()

    previous_handler = signal.signal(signal.SIGTERM, cancel)
    token = _REGISTERED_OPERATION.set((lock, cancelled))
    try:
        yield
    finally:
        _REGISTERED_OPERATION.reset(token)
        signal.signal(signal.SIGTERM, previous_handler)


@contextmanager
def deadline(seconds: int) -> Iterator[None]:
    """Bound commands and preserve any earlier deadline."""
    if type(seconds) is not int or seconds <= 0:
        raise ValueError("Operation deadline must be a positive whole number of seconds")
    end = time.monotonic() + seconds
    previous = _DEADLINE.get()
    token = _DEADLINE.set(min(previous, end) if previous is not None else end)
    try:
        yield
    finally:
        _DEADLINE.reset(token)


@contextmanager
def cleanup_deadline(seconds: int) -> Iterator[None]:
    """Bound revocation even after the primary operation deadline expires.

    Preserve the registered lock and cancellation state.
    """
    token = _DEADLINE.set(None)
    try:
        with deadline(seconds):
            yield
    finally:
        _DEADLINE.reset(token)


def remaining_timeout(cap: int = COMMAND_TIMEOUT) -> int:
    """Round down the command timeout to the remaining deadline."""
    if type(cap) is not int or cap <= 0:
        raise ValueError("Command timeout cap must be positive")
    end = _DEADLINE.get()
    remaining = min(cap, int(end - time.monotonic())) if end is not None else cap
    if remaining <= 0:
        raise CommandFailure(
            "Consumer operation deadline exhausted; retain partial evidence", timed_out=True
        )
    return remaining


def command(target: DelegationTarget, args: list[str], *, input_data: bytes | None = None) -> str:
    context = target.docker_context if isinstance(target, Target) else None
    try:
        scope = _REGISTERED_OPERATION.get()
        if scope is not None:
            lock, cancelled = scope
            return run(
                args,
                input_data=input_data,
                docker_context=context,
                timeout=remaining_timeout(),
                hold_lock=lock,
                cancelled=cancelled,
            )
        if _DEADLINE.get() is not None:
            return run(
                args,
                input_data=input_data,
                docker_context=context,
                timeout=remaining_timeout(),
            )
        return run(args, input_data=input_data, docker_context=context)
    except OSError:
        raise ValueError(
            f"Required {args[0]} command is unavailable; private diagnostics withheld"
        ) from None


def kubectl(target: Target, args: list[str]) -> str:
    return command(
        target,
        [
            "kubectl",
            "--kubeconfig",
            str(target.path("kubeconfig")),
            "--context",
            target.context,
            *args,
        ],
    )


def engine(target: Target) -> str:
    """Resolve the local socket for the explicit Docker context."""
    endpoint = json.loads(
        command(
            target,
            [
                "docker",
                "context",
                "inspect",
                target.docker_context,
                "--format",
                "{{json .Endpoints.docker.Host}}",
            ],
        )
    )
    if not isinstance(endpoint, str) or not endpoint.startswith(("unix://", "npipe://")):
        raise ValueError("Consumer profiles require a local Docker socket context")
    return endpoint


def prerequisites(target: Target, *, creating: bool = False) -> str:
    profile = load_profile(name=target.profile)
    version = command(target, ["kind", "version"]).split()
    if len(version) < 2 or version[1] != profile["kindVersion"]:
        raise ValueError("Consumer profile requires reviewed kind version")
    endpoint = engine(target)
    info = json.loads(
        command(
            target,
            [
                "docker",
                "--context",
                target.docker_context,
                "info",
                "--format",
                '{"os":{{json .OSType}},"architecture":{{json .Architecture}},"cpus":{{json .NCPU}},"memory":{{json .MemTotal}}}',
            ],
        )
    )
    if info.get("os") != "linux" or info.get("architecture") not in {"amd64", "x86_64"}:
        raise ValueError("Consumer kind nodes require a Linux amd64 Docker engine")
    if creating and (
        info.get("cpus", 0) < profile["minimumEngine"]["cpus"]
        or info.get("memory", 0) < profile["minimumEngine"]["memoryBytes"]
    ):
        raise ValueError("Docker engine does not meet reviewed consumer headroom minimums")
    return endpoint


def clusters(target: Target) -> list[str]:
    return command(target, ["kind", "get", "clusters"]).splitlines()


def node_identity(target: Target) -> dict[str, dict[str, Any]]:
    """Verify the exact named node containers and their identities."""
    names = command(target, ["kind", "get", "nodes", "--name", target.name]).splitlines()
    expected = {f"{target.name}-control-plane": "control-plane", f"{target.name}-worker": "worker"}
    if set(names) != set(expected) or len(names) != 2:
        raise ValueError("Consumer node topology is incomplete or foreign")
    return {name: inspect_node(target, name, name) for name in names}


def inspect_node(target: Target, reference: str, name: str) -> dict[str, Any]:
    """Verify a recorded container ID or newly created node name."""
    expected = {f"{target.name}-control-plane": "control-plane", f"{target.name}-worker": "worker"}
    if name not in expected:
        raise ValueError("Unexpected consumer node name")
    node = json.loads(
        command(
            target,
            [
                "docker",
                "--context",
                target.docker_context,
                "inspect",
                "--format",
                NODE_FORMAT,
                reference,
            ],
        )
    )
    if (
        node.get("cluster") != target.name
        or node.get("role") != expected[name]
        or node.get("name") != f"/{name}"
        or node.get("image") != load_profile(name=target.profile)["nodeImage"]
        or not re.fullmatch(r"[a-f0-9]{64}", node.get("id", ""))
    ):
        raise ValueError("Foreign node container identity")
    if target.https_port is not None:
        verify_listener(target, node)
    return node


def verify_listener(target: Target, node: dict) -> None:
    """Verify the loopback API binding and reviewed HTTPS port."""
    ports = node.get("ports", {})
    if node["role"] == "worker":
        expected = {"8443/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(target.https_port)}]}
        if ports != expected:
            raise ValueError("Worker listener differs from the reviewed loopback HTTPS mapping")
    else:
        bindings = ports.get("6443/tcp", [])
        if (
            set(ports) != {"6443/tcp"}
            or len(bindings) != 1
            or bindings[0].get("HostIp") != "127.0.0.1"
            or not bindings[0].get("HostPort", "").isdecimal()
        ):
            raise ValueError("Network profile API listener is not exclusively loopback")


def verify_context(target: Target) -> str:
    configuration = command(target, ["kind", "get", "kubeconfig", "--name", target.name])
    expected = yaml.safe_load(configuration)
    actual = yaml.safe_load(read_bounded(target.path("kubeconfig")))
    if (
        not isinstance(expected, dict)
        or expected.get("current-context") != target.context
        or not expected.get("clusters")
        or actual != expected
    ):
        raise ValueError("Dedicated consumer kubeconfig does not match the exact kind target")
    return configuration


def incarnation(target: Target) -> str:
    value = kubectl(
        target, ["get", "namespace", "kube-system", "-o", "jsonpath={.metadata.uid}"]
    ).strip()
    if not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", value):
        raise ValueError("Cluster incarnation is unavailable")
    return value


def tools(target: Target) -> dict[str, Any]:
    """Read public tool versions and verify the kubectl minor skew."""
    client = json.loads(command(target, ["kubectl", "version", "--client", "-o", "json"]))
    version = client.get("clientVersion", {}).get("gitVersion", "")
    if not re.fullmatch(r"v1\.(?:34|35|36)\.[0-9]+", version):
        raise ValueError("kubectl must be a supported adjacent minor of Kubernetes 1.35")
    return {
        "kind": command(target, ["kind", "version"]).strip(),
        "kubectl": version,
        "docker": json.loads(
            command(
                target,
                [
                    "docker",
                    "--context",
                    target.docker_context,
                    "version",
                    "--format",
                    '{"client":{{json .Client.Version}},"server":{{json .Server.Version}}}',
                ],
            )
        ),
    }


def verify_nodes(nodes: dict[str, dict[str, Any]], *, profile: str = "isolated-local") -> None:
    for node in nodes.values():
        budget = load_profile(name=profile)["nodes"][node["role"]]
        if (
            node["memory"] != budget["memoryBytes"]
            or node["cpu"] != budget["cpus"] * 10**9
            or node["pids"] != 2048
        ):
            raise ValueError("Owned node resource budget differs from the reviewed profile")


def read_readiness(target: Target, *, wait: bool = False) -> list[dict[str, Any]]:
    """Wait for bootstrap controllers to converge when requested.

    Ready conditions can precede removal of bootstrap NoSchedule
    taints. Creation waits at most 90 seconds, and ordinary health
    observes immediately. Propagate command and parsing failures.
    """
    deadline = time.monotonic() + 90
    while True:
        data = json.loads(kubectl(target, ["get", "nodes", "-o", "json"]))
        try:
            return check_readiness(target, data)
        except ValueError:
            remaining = deadline - time.monotonic()
            if not wait or remaining <= 0:
                raise
            print("Waiting for complete node readiness and placement...", flush=True)
            time.sleep(min(2, remaining))


def check_readiness(target: Target, data: dict[str, Any]) -> list[dict[str, Any]]:
    items = data.get("items", [])
    expected = {f"{target.name}-control-plane", f"{target.name}-worker"}
    if len(items) != 2 or {item.get("metadata", {}).get("name") for item in items} != expected:
        raise ValueError("Unexpected Kubernetes node topology")
    result = []
    for item in items:
        labels = item.get("metadata", {}).get("labels", {})
        role = item["metadata"]["name"].removeprefix(f"{target.name}-")
        conditions = {
            entry["type"]: entry["status"] for entry in item.get("status", {}).get("conditions", [])
        }
        if (
            labels.get(LABEL) != target.consumer
            or labels.get("k8s-infrastructure.io/role") != role
            or labels.get("kubernetes.io/os") != "linux"
            or labels.get("kubernetes.io/arch") != "amd64"
            or item.get("spec", {}).get("unschedulable", False)
            or conditions.get("Ready") != "True"
            or any(
                conditions.get(key) != "False"
                for key in ("MemoryPressure", "DiskPressure", "PIDPressure")
            )
            or conditions.get("NetworkUnavailable", "False") != "False"
        ):
            raise ValueError("Consumer node identity/readiness/pressure is not qualified")
        taints = item.get("spec", {}).get("taints", [])
        if any(
            taint.get("effect") in {"NoSchedule", "NoExecute"}
            and not (
                role == "control-plane"
                and taint.get("key") == "node-role.kubernetes.io/control-plane"
                and taint.get("effect") == "NoSchedule"
            )
            for taint in taints
        ):
            raise ValueError("Consumer node placement has an unexpected blocking taint")
        version = item.get("status", {}).get("nodeInfo", {}).get("kubeletVersion", "")
        if version != "v1.35.0":
            raise ValueError("Consumer node Kubernetes version differs from pinned image")
        capacity = item.get("status", {}).get("allocatable", {})
        if not all(
            isinstance(capacity.get(key), str) and capacity[key]
            for key in ("cpu", "memory", "pods")
        ):
            raise ValueError("Node allocatable capacity is unavailable")
        capacity_policy = verify_allocatable(
            item["status"], load_profile(name=target.profile)["nodes"][role]
        )
        result.append(
            {
                **capacity_policy,
                "name": item["metadata"]["name"],
                "role": role,
                "taints": [
                    {key: entry[key] for key in ("key", "effect") if key in entry}
                    for entry in taints
                ],
                "allocatable": {key: capacity[key] for key in ("cpu", "memory", "pods")},
            }
        )
    return result
