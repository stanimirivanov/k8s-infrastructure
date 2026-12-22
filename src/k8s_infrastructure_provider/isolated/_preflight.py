"""Read-only admission for a fresh isolated-network-local installation."""

import hashlib
import json
import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

import yaml

from ._profile import Target
from ._runtime import Runtime
from ._state import read_bounded

type Document = dict[str, Any]

# Bind the installed decision to the exact reviewed checkout inputs, even offline.
_INPUTS = {
    "network": (
        "releases.json",
        "adc99e85431a74a89d6f3891691f87735a6aa18e4493fb8269acde7528ac65dc",
    ),
    "values": (
        "cilium-values.yaml",
        "86c8843744e42235a9e86238506292937c547ea3b15a17bd79faf72bd4100487",
    ),
    "database": (
        "database/releases.json",
        "6d6d31334298c3dc85c3f4137247b1c3925ef0db19cd67e7fdcb187da22b9846",
    ),
}


def _matches(path: Path, digest: str) -> bool:
    return hashlib.sha256(read_bounded(path).encode()).hexdigest() == digest


def _available() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    raise ValueError("Missing MemAvailable")


@dataclass
class _Report:
    blockers: dict[str, str] = field(default_factory=dict)
    observed: Document = field(default_factory=dict)

    def check(self, key: str, fix: str, probe: Callable[[], object]) -> bool:
        """Continue independent probes without returning private native errors."""
        try:
            if probe() is not False:
                return True
        except (
            OSError,
            RuntimeError,
            OverflowError,
            ValueError,
            TypeError,
            LookupError,
            AttributeError,
            yaml.YAMLError,
        ):
            pass
        self.blockers[key] = fix
        return False


def _tools(report: _Report, run: Callable[[list[str]], str], kind: str) -> None:
    def client() -> bool:
        value = json.loads(run(["kubectl", "version", "--client", "-o", "json"]))
        return bool(
            value["clientVersion"]["gitVersion"] == "v1.35.0"
            and value["kustomizeVersion"] == "v5.7.1"
        )

    report.check(
        "kubectl", "Stage kubectl v1.35.0 with Kustomize v5.7.1 for database rendering.", client
    )
    report.check(
        "kind",
        f"Stage kind {kind}.",
        lambda: run(["kind", "version"]).split()[:2] == ["kind", kind],
    )
    report.check(
        "helm",
        "Stage Helm v4.1.4.",
        lambda: run(["helm", "version", "--template", "{{.Version}}"]) == "v4.1.4",
    )
    report.check(
        "docker",
        "Install Docker CLI and check PATH.",
        lambda: run(["docker", "--version"]).startswith("Docker version "),
    )


def _storage(report: _Report, key: str, root: Path) -> bool:
    if not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir():
        return False
    stats = os.statvfs(root)
    available = stats.f_bavail * stats.f_frsize
    report.observed[key + "FreeDiskBytes"] = available
    return available > 0 and (not stats.f_files or stats.f_favail > 0)


def _usage(text: str) -> tuple[float, int]:
    cpu = 0.0
    memory = 0
    for line in text.splitlines():
        match = re.fullmatch(r"(\d+\.\d+)%\s+(\d+(?:\.\d+)?)([KMGT]iB|B) / .+", line)
        if not match:
            raise ValueError("Unrecognized Docker stats")
        cpu += float(match[1]) / 100
        if not math.isfinite(cpu):
            raise ValueError("Invalid Docker CPU sample")
        memory += math.ceil(
            float(match[2]) * 1024 ** ("B", "KiB", "MiB", "GiB", "TiB").index(match[3])
        )
    return cpu, memory


def _engine(report: _Report, docker: Callable[..., str], profile: Document) -> None:
    info = json.loads(docker("info", "--format", Runtime.INFO_FORMAT))
    cpus, memory = info["cpus"], info["memory"]
    if (
        type(cpus) is not int
        or type(memory) is not int
        or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+[\w.+-]*", info["version"])
    ):
        raise ValueError("Invalid engine metadata")
    report.observed.update(engineCpus=cpus, engineBytes=memory, dockerVersion=info["version"])
    minimum = profile["minimumEngine"]
    report.check(
        "architecture",
        "Select Linux amd64 Docker.",
        lambda: info["os"] == "linux" and info["architecture"] in {"amd64", "x86_64"},
    )
    report.check(
        "engineCpu",
        "Raise Docker CPU allocation to the profile minimum.",
        lambda: cpus >= minimum["cpus"],
    )
    report.check(
        "engineMemory",
        "Raise Docker RAM allocation to the profile minimum.",
        lambda: memory >= minimum["memoryBytes"],
    )
    report.check(
        "dockerDisk",
        "Check free space and inodes on the local Docker volume.",
        lambda: _storage(report, "docker", Path(info["root"])),
    )

    def headroom() -> None:
        used_cpu, used_memory = _usage(
            docker("stats", "--no-stream", "--format", "{{.CPUPerc}} {{.MemUsage}}")
        )
        free_cpu, free_memory = cpus - used_cpu, memory - used_memory
        report.observed.update(engineFreeCpus=free_cpu, engineFreeBytes=free_memory)
        report.check(
            "freeCpu",
            "Choose an idle window with the requested node CPUs free.",
            lambda: free_cpu >= report.observed["nodeCpus"],
        )
        report.check(
            "freeMemory",
            "Free Docker RAM for both node caps.",
            lambda: free_memory >= report.observed["nodeBytes"],
        )

    report.check("usage", "Check Docker stats for all running containers.", headroom)


def _local(report: _Report, target: Target, profile: Document) -> None:
    nodes = profile["nodes"].values()
    report.observed.update(
        nodeCpus=sum(n["cpus"] for n in nodes),
        nodeBytes=sum(n["memoryBytes"] for n in nodes),
        minimumEngine=profile["minimumEngine"],
    )

    def memory() -> bool:
        available = _available()
        report.observed["hostAvailableBytes"] = available
        return available >= int(report.observed["nodeBytes"])

    report.check("hostMemory", "Check Linux MemAvailable and free RAM for both nodes.", memory)
    report.check(
        "stateDisk",
        "Check state volume space and inodes.",
        lambda: _storage(report, "state", target.state_root),
    )


def _vacant(target: Target, *, locked: bool) -> bool:
    if not locked:
        with target.mutation():
            pass
    target.check_state()
    return not target.directory.exists() or not any(target.directory.iterdir())


def assess_creation(
    target: Target, runtime: Runtime, listener: Callable[[Target], None], *, locked: bool
) -> tuple[Document, str | None]:
    """Return sanitized findings separately from the private local socket identity."""
    if target.profile != "isolated-network-local":
        raise ValueError("Select isolated-network-local for disposable preflight")
    report = _Report()
    profiles = runtime.profiles

    def run(args: list[str]) -> str:
        return runtime.command(target, args).strip()

    profile = profiles.expected(target.profile)
    _local(report, target, profile)
    report.check(
        "profile",
        "Restore the reviewed network profile.",
        lambda: profiles.load_profile(name=target.profile),
    )
    root = profiles.root / "clusters/local-kind" / target.profile
    for key, (name, digest) in _INPUTS.items():
        report.check(
            key,
            f"Restore {name} from the matching provider revision.",
            partial(_matches, root / name, digest),
        )
    _tools(report, run, profile["kindVersion"])

    report.check(
        "state",
        "Check for an active operation. Preserve existing state and inspect recovery.",
        partial(_vacant, target, locked=locked),
    )
    report.check(
        "listener",
        "Release the selected loopback port or review a new selection.",
        lambda: listener(target),
    )
    endpoint = None

    def context() -> bool:
        nonlocal endpoint
        endpoint = runtime.engine(target)
        return endpoint.startswith("unix:///") and len(endpoint) > len("unix:///")

    if report.check("context", "Select an accessible local Unix Docker context.", context):
        report.check(
            "target",
            "Inspect the existing cluster before reuse.",
            lambda: target.name not in run(["kind", "get", "clusters"]).splitlines(),
        )

        def docker(*args: str) -> str:
            return run(["docker", "--context", target.docker_context, *args])

        def vacant_nodes() -> bool:
            names = docker("ps", "--all", "--format", "{{.Names}}").splitlines()
            return not {target.name + "-control-plane", target.name + "-worker"}.intersection(names)

        report.check(
            "containers",
            "Inspect conflicting node containers, including stopped nodes.",
            vacant_nodes,
        )
        report.check(
            "nodeImage",
            "Stage the exact reviewed kind node image in this context.",
            lambda: (
                docker("image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", profiles.image)
                == "linux/amd64"
            ),
        )
        report.check(
            "engine",
            "Check the selected Docker server and its version.",
            lambda: _engine(report, docker, profile),
        )
    return {
        "nodeImage": profiles.image,
        "cluster": target.name,
        "dockerContext": target.docker_context,
        "httpsPort": target.https_port,
        "execution": "not-performed",
        "blockers": report.blockers,
        "observed": report.observed,
        "unknowns": {
            "upstream": "Cilium chart and CRDs, Gateway API, database manifests and workload image reachability not probed. Review access before installation.",
            "disk": "No measured installation disk minimum. Check both volumes and free inodes.",
            "peak": "Docker stats estimate current usage only. Confirm an idle window for host CPU and bootstrap peaks.",
        },
    }, endpoint
