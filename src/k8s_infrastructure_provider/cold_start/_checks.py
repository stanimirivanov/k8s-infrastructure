"""Offline request checks and Linux host evidence for cold starts."""

from __future__ import annotations

import os
import socket
import struct
from pathlib import Path

from .. import host_admission  # noqa: TID252  Use the selected archive.
from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ._types import Document

admission = host_admission.compat
host = admission.observation
MINIMAL_PROFILE = isolated.MINIMAL_PROFILE


def validate_request(target: Target, request: Document, artifact_digest: str) -> None:
    """Bind the fresh admission to this artifact and the full enclosing node budget."""
    host_admission.validate(request)
    if request["target"] != target.name or request["artifactDigest"] != artifact_digest:
        raise failure.IdentityMismatch("Admission target/artifact mismatch")
    workloads = [item for item in request["memory"] if item["kind"] == "workload"]
    if sum(item["limitBytes"] for item in workloads) != 12 * admission.GIB or any(
        "cgroup" in item for item in workloads
    ):
        raise ValueError("Fresh nodes require an uncredited full 12GiB workload reservation")
    if any(
        sum(item["limitBytes"] for item in request["disk"] if item["category"] == category) != bound
        for category, bound in admission.CATEGORIES.items()
    ):
        raise ValueError("Reserve the full reviewed disk category envelopes for bootstrap")


def preview(target: Target, action: str = "create") -> Document:
    """Describe the pre-Cilium operation without accessing the host."""
    return {
        "action": action,
        "target": target.name,
        "profile": target.profile,
        **({"loopbackHttpsPort": target.https_port} if target.https_port is not None else {}),
        "stage": "pre-cilium",
        "installedAcceptance": False,
        "execution": "not-performed",
        "effects": (
            "Delete exact journaled container IDs; retain evidence tombstone"
            if action == "down"
            else "Create absent owned nodes with caps before start; retain on failure"
        ),
    }


def environment(context: str, overlay: dict[str, str]) -> dict[str, str]:
    result = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("DOCKER_", "KIND_EXPERIMENTAL_", "HELM_KUBE", "BOUNDED_DOCKER_"))
        and key not in {"KUBECONFIG", "KUBERNETES_MASTER"}
    }
    return {**result, **overlay, "DOCKER_CONTEXT": context, "KIND_EXPERIMENTAL_PROVIDER": "docker"}


def validate_engine(info: Document) -> None:
    if (
        info.get("Driver") not in {"overlay2", "overlayfs"}
        or info.get("CgroupVersion") != "2"
        or info.get("CgroupDriver") != "systemd"
        or "desktop" in info.get("OperatingSystem", "").lower()
        or any(
            not info.get(key) for key in ("MemoryLimit", "SwapLimit", "CpuCfsQuota", "PidsLimit")
        )
    ):
        raise ValueError(
            "Only native systemd cgroup-v2 dockerd with verified overlay2/overlayfs stores is supported"
        )


def listener_available(target: Target) -> None:
    if target.https_port is not None:
        # Docker still has to acquire this exact binding at the first start.
        with socket.socket() as listener:
            try:
                listener.bind(("127.0.0.1", target.https_port))
            except OSError as error:
                raise ValueError("Reviewed loopback HTTPS port is unavailable") from error


def kernel_metrics(path: Path, memory: int) -> Document:
    """Read kernel lifetime peaks without resetting them; refuse absent controllers."""

    def pairs(name: str) -> dict[str, int]:
        return {
            key: int(value)
            for key, value in (line.split() for line in (path / name).read_text().splitlines())
        }

    quota, period = map(int, (path / "cpu.max").read_text().split())
    if (
        int((path / "memory.max").read_text()) != memory
        or int((path / "memory.swap.max").read_text()) != 0
        or quota != 2 * period
        or period <= 0
        or int((path / "pids.max").read_text()) != 2048
    ):
        raise ValueError("Kernel controller caps differ from creation policy")
    peak = int((path / "memory.peak").read_text())
    events, cpu = pairs("memory.events"), pairs("cpu.stat")
    if not 0 < peak <= memory or any(events[key] != 0 for key in ("oom", "oom_kill")):
        raise ValueError("Kernel peak exceeded cap or OOM observed")
    return {
        "memoryPeakBytes": peak,
        "memoryEvents": events,
        "cpuStat": cpu,
        "cgroupIdentity": admission.digest([path.stat().st_dev, path.stat().st_ino]),
    }


def artifact_path(target: Target, suffix: str) -> Path:
    if suffix not in {"bounded-docker", "bootstrap.json", "bootstrap.pending", "network.lock"}:
        raise ValueError("Unknown bootstrap artifact")
    path = target.directory / f"{target.name}.{suffix}"
    if any(p.is_symlink() for p in (path, path.parent)):
        raise ValueError("Redirected bootstrap artifact")
    return path


def verify_journals(target: Target, owner: Document, journals: list[Document]) -> None:
    expected = {f"{target.name}-{role}" for role in ("control-plane", "worker")}
    if (
        len(journals) != 2
        or {item["name"] for item in journals} != expected
        or any(
            item["nonce"] != owner["nonce"]
            or item["target"] != target.name
            or item["phase"] != "started"
            for item in journals
        )
    ):
        raise failure.Failure({"category": "identity-mismatch", "phase": "node-identity"})


def tooling_metrics(request: Document) -> list[Document]:
    result = []
    for item in request["memory"]:
        if item["kind"] == "tooling":
            path = Path(item["cgroup"])
            peak = int((path / "memory.peak").read_text())
            events = dict(
                line.split() for line in (path / "memory.events").read_text().splitlines()
            )
            if peak > item["limitBytes"] or any(int(events[key]) for key in ("oom", "oom_kill")):
                raise ValueError("Tooling lifetime peak or OOM exceeds admission")
            result.append(
                {"id": item["id"], "lifetimeMemoryPeakBytes": peak, "memoryEvents": events}
            )
    return result


def native_process(pid: int, executable: str) -> list[str]:
    """Privileged observation may be required; unknown namespaces never imply locality."""
    proc = Path(f"/proc/{pid}")
    if (
        proc.joinpath("exe").resolve(strict=True).name != executable
        or proc.joinpath("ns/mnt").stat().st_ino != Path("/proc/self/ns/mnt").stat().st_ino
        or proc.joinpath("root").stat().st_dev != Path("/").stat().st_dev
        or proc.joinpath("root").stat().st_ino != Path("/").stat().st_ino
    ):
        raise ValueError("Daemon is not on the observed physical host")
    return [value.decode() for value in proc.joinpath("cmdline").read_bytes().split(b"\0") if value]


def peer(socket_path: str) -> int:
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(5)
        connection.connect(socket_path)
        pid, uid, _ = struct.unpack(
            "3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        )
    if uid != 0:
        raise ValueError("Only rootful native daemons supported")
    return int(pid)


def option(args: list[str], name: str, default: str) -> str:
    matches = [arg.split("=", 1)[1] for arg in args if arg.startswith(name + "=")]
    matches += [args[index + 1] for index, arg in enumerate(args[:-1]) if arg == name]
    if len(matches) > 1:
        raise ValueError("Ambiguous daemon configuration")
    return matches[0] if matches else default


def verify_stores(
    request: Document, observation: host_admission.Observation | None, stores: dict[str, list[Path]]
) -> None:
    """Charge shared cache through free space; never credit its existing images."""
    if observation is not None:
        accounts = [observation["disk"][item["id"]]["physicalId"] for item in request["disk"]]
        if len(set(accounts)) != len(accounts):
            raise ValueError("Physical disk account aliases are unsupported for bootstrap")
        # Fresh bootstrap reserves the full 35GiB, including retained/preparation
        # directories; existing bytes never reduce the future growth reservation.
        for item in request["disk"]:
            observation["disk"][item["id"]]["residentBytes"] = 0
    all_stores = [path for paths in stores.values() for path in paths]
    for category, paths in stores.items():
        _coverage(request, category, paths, all_stores)


def _coverage(request: Document, category: str, paths: list[Path], all_stores: list[Path]) -> None:
    required = {path.stat().st_dev for path in paths}
    covered = set()
    for item in request["disk"]:
        if item["category"] != category:
            continue
        path = host.ordinary_path(item["path"])
        device = path.stat().st_dev
        if device not in required or any(
            path.is_relative_to(other) or other.is_relative_to(path) for other in all_stores
        ):
            raise ValueError("Use disjoint reservation directories on the Docker store filesystem")
        if item["limitBytes"] > 0:
            covered.add(device)
    if covered != required:
        raise ValueError("Missing positive reservation for physical Docker store")
