"""Read the selected Kubernetes API, Linux cgroups and physical stores."""

import json
import os
import re
import subprocess  # noqa: S404  Classify bounded runner errors.
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..cold_start import compat as cold  # noqa: TID252  Use the selected archive.
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ._inventory import API_LIMIT, POD_LIMIT, POD_SLICE, SCOPE, SCOPE_LIMIT, pod_attempts
from ._model import CPU_FIELDS, Document

host = admission.observation
bootstrap = cold.checks
digest = admission.digest


def read_api(target: Target, kubeconfig: str, route: str, *, timeout: int) -> Document:
    """Use a fixed raw GET, withholding private stdout/stderr and bounding pipe bytes."""
    if route not in {f"/api/v1/pods?limit={POD_LIMIT}", "/api/v1/namespaces/kube-system"}:
        raise ValueError("Unsupported resource peak API route")
    # Pass the exact verified bytes via an anonymous descriptor. A subsequent
    # edit to the persisted kubeconfig cannot redirect these raw GET requests.
    with os.fdopen(os.memfd_create("resource-peaks-kubeconfig"), "w+b") as configuration:
        configuration.write(kubeconfig.encode())
        configuration.seek(0)
        return api_get(target, route, timeout, configuration.fileno())


def api_get(target: Target, route: str, timeout: int, configuration: int) -> Document:
    command = [
        "kubectl",
        "--kubeconfig",
        f"/proc/self/fd/{configuration}",
        "--context",
        target.context,
        f"--request-timeout={timeout}s",
        "get",
        "--raw",
        route,
    ]
    try:
        output = failure.checked_output(
            command,
            Path.cwd(),
            env=bootstrap.environment(target.docker_context, {}),
            timeout=timeout,
            limit=API_LIMIT,
            pass_fds=(configuration,),
        )
    except subprocess.CalledProcessError as error:
        raise failure.CommandFailure(
            "Resource API request unavailable", exit_code=error.returncode
        ) from None
    except subprocess.TimeoutExpired:
        raise TimeoutError("Resource API request exceeded its deadline") from None
    except failure.OutputLimitExceeded:
        raise ValueError("Resource API response exceeds collection bound") from None
    payload = json.loads(output)
    if not isinstance(payload, dict):
        raise ValueError("Resource API response is not an object")
    return payload


def inventory(
    target: Target, kubeconfig: str, nodes: set[str], window_start_ns: int, *, timeout: int
) -> list[Document]:
    return pod_attempts(
        read_api(target, kubeconfig, f"/api/v1/pods?limit={POD_LIMIT}", timeout=timeout),
        nodes,
        window_start_ns=window_start_ns,
    )


def container_scopes(node: Path) -> dict[str, Path]:
    """Traverse only the bounded systemd kubepods hierarchy below the owned node."""
    root = node / "kubepods.slice"
    if not root.exists():
        return {}
    if root.is_symlink():
        raise ValueError("Unexpected kubepods cgroup path")
    result: dict[str, Path] = {}
    for reference, path in _scopes(root):
        if reference in result:
            raise ValueError("Duplicate container cgroup scope")
        result[reference] = path
    return result


def _scopes(root: Path) -> Iterator[tuple[str, Path]]:
    pending = [(root, 0)]
    count = 0
    while pending:
        directory, depth = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                count += 1
                if count > SCOPE_LIMIT:
                    raise ValueError("Cgroup inventory exceeds collection bound")
                if not entry.is_dir(follow_symlinks=False):
                    continue
                if match := SCOPE.fullmatch(entry.name):
                    yield match.group(1), Path(entry.path)
                elif depth < 2 and POD_SLICE.fullmatch(entry.name):
                    pending.append((Path(entry.path), depth + 1))


def physical_ids(paths: dict[str, Path], host_id: str) -> Document:
    result = {}
    mounts = host.mount_records()
    for label, path in paths.items():
        if path.resolve(strict=True) != path:
            raise failure.IdentityMismatch("Physical store path was redirected")
        host.physical_filesystem(path, mounts=mounts)
        info = path.stat()
        result[label] = {
            "filesystemId": digest([host_id, info.st_dev]),
            "physicalPathId": digest([host_id, info.st_dev, info.st_ino]),
        }
    return result


def observe_filesystems(paths: dict[str, Path], expected: Document, host_id: str) -> Document:
    """Use native block counters once per real filesystem and detect changed mounts."""
    if physical_ids(paths, host_id) != expected:
        raise failure.IdentityMismatch("Physical store identity changed")
    result = {}
    for label, path in paths.items():
        key = expected[label]["filesystemId"]
        if key not in result:
            value = os.statvfs(path)
            if not 0 <= value.f_bavail <= value.f_bfree <= value.f_blocks or value.f_frsize <= 0:
                raise ValueError("Invalid physical filesystem counters")
            result[key] = {
                "usedBytes": (value.f_blocks - value.f_bfree) * value.f_frsize,
                "availableBytes": value.f_bavail * value.f_frsize,
            }
    if physical_ids(paths, host_id) != expected:
        raise failure.IdentityMismatch("Physical store identity changed during observation")
    return result


def verify_incarnation(target: Target, kubeconfig: str, expected: str, timeout: int = 5) -> None:
    observed = read_api(target, kubeconfig, "/api/v1/namespaces/kube-system", timeout=timeout)
    if observed.get("metadata", {}).get("uid") != expected:
        raise failure.IdentityMismatch("Cluster incarnation changed during collection")


def counter(text: str) -> int:
    if re.fullmatch(r"[0-9]{1,20}", text) is None:
        raise ValueError("Invalid kernel counter")
    value = int(text)
    if value >= 2**64:
        raise ValueError("Kernel counter overflow")
    return value


def read_at(directory: int, name: str) -> str:
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
    with os.fdopen(descriptor, encoding="ascii") as file:
        text = file.read(8193)
    if len(text) > 8192:
        raise ValueError("Kernel counter document too large")
    return text


def file_identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def read_cgroup(path: Path, *, with_population: bool = False) -> Document:
    """Read cgroup-v2 native counters, holding the same directory for every file."""
    with _directory(path) as descriptor:
        return _counters(descriptor, with_population=with_population)


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield descriptor
        if not os.path.samestat(os.fstat(descriptor), path.stat(follow_symlinks=False)):
            raise failure.IdentityMismatch("Cgroup lifetime changed during observation")
    finally:
        os.close(descriptor)


@contextmanager
def node_scope(
    path: Path, expected: str, elapsed: Callable[[], int]
) -> Iterator[tuple[Document | None, Path]]:
    """Pin the original node before reading counters or descending into its Pod scopes."""
    with _directory(path) as descriptor:
        identity = file_identity(os.fstat(descriptor))
        if digest(list(identity)) != expected:
            raise failure.IdentityMismatch("Node cgroup lifetime changed")
        try:
            metric: Document | None = {
                **_counters(descriptor, with_population=False),
                "elapsedNs": elapsed(),
            }
        except (OSError, ValueError):
            metric = None
        yield metric, Path(f"/proc/self/fd/{descriptor}")


def _counters(descriptor: int, *, with_population: bool) -> Document:
    population = {}
    identity = file_identity(os.fstat(descriptor))
    memory = counter(read_at(descriptor, "memory.current").strip())
    peak = counter(read_at(descriptor, "memory.peak").strip())
    cpu = {}
    for line in read_at(descriptor, "cpu.stat").splitlines():
        name, value = line.split()
        if name in CPU_FIELDS:
            if name in cpu:
                raise ValueError("Duplicate kernel counter")
            cpu[name] = counter(value)
    if peak < memory or cpu.keys() != CPU_FIELDS.keys():
        raise ValueError("Missing or inconsistent cgroup counters")
    if with_population:
        events = dict(line.split() for line in read_at(descriptor, "cgroup.events").splitlines())
        status = events.get("populated")
        if status not in {"0", "1"}:
            raise ValueError("Cgroup population unavailable")
        population["populated"] = status == "1"
    return {
        "cgroupIdentity": digest(list(identity)),
        "memoryCurrentBytes": memory,
        "lifetimeMemoryPeakBytes": peak,
        "cpu": {label: cpu[name] for name, label in CPU_FIELDS.items()},
        **population,
    }


def observe_tooling(request: Document, expected: Document | None = None) -> Document:
    """Verify the current collector is charged to existing enforced tooling accounts."""
    identity = host.memory_observation(request)
    result = {}
    for account in request["memory"]:
        if account["kind"] != "tooling":
            continue
        name = account["id"]
        path = Path(account["cgroup"])
        with _directory(path) as descriptor:
            metric = _counters(descriptor, with_population=False)
            if metric["cgroupIdentity"] != identity[name]["cgroupId"] or (
                expected is not None and metric["cgroupIdentity"] != expected[name]
            ):
                raise failure.IdentityMismatch("Tooling account lifetime changed")
            events = dict(
                line.split() for line in read_at(descriptor, "memory.events").splitlines()
            )
        if metric["lifetimeMemoryPeakBytes"] > account["limitBytes"] or any(
            counter(events[key]) for key in ("oom", "oom_kill")
        ):
            raise ValueError("Tooling peak or OOM exceeds admitted budget")
        result[name] = {
            **metric,
            "memoryLimitBytes": account["limitBytes"],
            "cpuLimitMillicores": account["cpuMillicores"],
        }
    return result


def tooling_endpoint(request: Document, expected: Document) -> Document:
    return {
        key: {**value, "elapsedNs": time.monotonic_ns()}
        for key, value in observe_tooling(request, expected).items()
    }


def cgroup_sample(
    path: Path, elapsed: Callable[[], int], *, with_population: bool = False
) -> Document | None:
    try:
        return {**read_cgroup(path, with_population=with_population), "elapsedNs": elapsed()}
    except (OSError, ValueError):
        return None
