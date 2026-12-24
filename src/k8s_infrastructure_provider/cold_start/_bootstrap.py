"""Explicit, admitted minimal-demo cold bootstrap; no CNI or consumer handoff."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess  # noqa: S404  Native kind and Docker commands only.
import threading
import time
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .. import host_admission  # noqa: TID252  Use the selected archive.
from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..capacity import Repair  # noqa: TID252  Use the selected archive.
from ..database import compat as database  # noqa: TID252  Use the selected archive.
from ..delegated_argo import compat as argo  # noqa: TID252  Use the selected archive.
from ..isolated import (  # noqa: TID252  Use the selected archive.
    Commands,
    Lifecycle,
    Target,
)
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ..sources import source_paths  # noqa: TID252  Use the selected archive.
from . import _docker as bounded_docker
from ._checks import (
    artifact_path,
    environment,
    kernel_metrics,
    listener_available,
    native_process,
    option,
    peer,
    tooling_metrics,
    validate_engine,
    validate_request,
    verify_journals,
    verify_stores,
)
from ._types import Document

admission = host_admission.compat
host = admission.observation
MINIMAL_PROFILE = isolated.MINIMAL_PROFILE

NETWORK_RELEASE_PATH = Path("clusters/local-kind/isolated-network-local/releases.json")


def write_receipt(target: Target, receipt: Document) -> None:
    """Use the same atomic, durable journal writer as stopped-node creation."""
    artifact_path(target, "bootstrap.pending")
    bounded_docker.write_receipt(artifact_path(target, "bootstrap.json"), receipt)


def run_kind(target: Target, overlay: dict[str, str], timeout: int) -> None:
    """Retain failed nodes and terminate the entire kind process group on interruption."""
    args = [
        "kind",
        "create",
        "cluster",
        "--name",
        target.name,
        "--config",
        str(target.path("kind.yaml")),
        "--kubeconfig",
        str(target.path("kubeconfig")),
        "--wait",
        "0s",
        "--retain",
    ]
    with subprocess.Popen(  # noqa: S603  Fixed kind command and selected target.
        args,
        env=environment(target.docker_context, overlay),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        try:
            code = process.wait(timeout=timeout)
        except BaseException:
            failure.terminate(process)
            raise
    if code:
        raise subprocess.CalledProcessError(code, "kind")


class HostMonitor:
    """Sample physical memory during an admitted cold or network operation."""

    def __init__(self) -> None:
        self.started = time.monotonic()
        self.floor: list[int] = []
        self.stop = threading.Event()
        self.sampler = threading.Thread(target=self.sample, daemon=True)

    def sample(self) -> None:
        while not self.stop.wait(0.5):
            self.sample_once()

    def sample_once(self) -> None:
        """Treat an unavailable memory reading as a floor breach."""
        try:
            self.floor.append(host.mem_available())
        except (OSError, ValueError):
            self.floor.append(0)

    def finish(self) -> None:
        self.stop.set()
        if self.sampler.is_alive():
            self.sampler.join(timeout=2)

    def record_floor(self, receipt: Document) -> None:
        """Publish the same memory evidence for bootstrap and network attempts."""
        self.finish()
        receipt.update(
            sampledHostMemoryFloorBytes=min(self.floor, default=0),
            hostMemorySamplingIntervalSeconds=0.5,
            finishedAt=int(time.time()),
        )

    def record(self, receipt: Document) -> None:
        self.record_floor(receipt)
        receipt["elapsedSeconds"] = round(time.monotonic() - self.started, 3)


@dataclass
class Bootstrap:
    """Bind this checkout's lifecycle, capped worker and image continuation."""

    lifecycle: Lifecycle
    commands: Commands
    docker: bounded_docker.DockerAdapter

    def __post_init__(self) -> None:
        """Reject a worker bound to another provider's files."""
        if self.lifecycle.profiles is not self.docker.profiles:
            raise ValueError("Bootstrap and bounded worker require the same profile source")

    @property
    def root(self) -> Path:
        """Resolve declarations from the same lifecycle as the capped worker."""
        return self.lifecycle.profiles.root

    def source_digest(
        self, *, network_release: bytes | None = None, database_release: bytes | None = None
    ) -> str:
        """Bind the complete source tree and selected declarations, including local edits."""
        root = self.root
        files = {
            *source_paths(root),
            *(p.relative_to(root) for p in (root / "clusters/local-kind").rglob("*.yaml")),
            Path("uv.lock"),
            argo.SELECTION_PATH,
        }
        overrides = {NETWORK_RELEASE_PATH: network_release, database.RELEASE_PATH: database_release}
        return admission.digest(
            {
                str(path): hashlib.sha256(
                    data if data is not None else (root / path).read_bytes()
                ).hexdigest()
                for path, data in (dict.fromkeys(files) | overrides).items()
            }
        )

    def cached_image(self, target: Target) -> None:
        image = self.lifecycle.profiles.load_profile(name=target.profile)["nodeImage"]
        result = json.loads(
            self.lifecycle.runtime.command(
                target,
                [
                    "docker",
                    "--context",
                    target.docker_context,
                    "image",
                    "inspect",
                    "--format",
                    '{"digests":{{json .RepoDigests}},"os":{{json .Os}},"architecture":{{json .Architecture}}}',
                    image,
                ],
            )
        )
        repository, digest = image.split("@", 1)
        repository = repository.split(":", 1)[0]
        if (
            not isinstance(result, dict)
            or repository + "@" + digest not in (result.get("digests") or [])
            or result.get("os") != "linux"
            or result.get("architecture") != "amd64"
        ):
            raise ValueError("Exact node image must already be cached")

    def qualify(self, target: Target, request: Document, expected_host_id: str) -> Document:
        """Require a disposable consumer before issuing cold evidence."""
        return self.create(target, request, expected_host_id, qualification=True)

    def create(
        self,
        target: Target,
        request: Document,
        expected_host_id: str,
        *,
        qualification: bool = False,
    ) -> Document:
        """Check admission immediately before reserving an absent target."""
        if qualification and not target.consumer.startswith("qual-"):
            raise ValueError("Cold bootstrap qualification requires disposable qual- consumer")
        with isolated.deadline(900):
            return self._create(target, request, expected_host_id, qualification=qualification)

    def _admit(
        self, target: Target, request: Document, expected_host_id: str
    ) -> tuple[str, Document]:
        if target.profile != MINIMAL_PROFILE:
            raise ValueError("Dedicated bootstrap requires minimal-demo profile")
        with failure.phase("request-validation", "invalid-configuration"):
            validate_request(target, request, self.source_digest())

        with failure.phase("prerequisites", "missing-prerequisite"):
            endpoint = self.lifecycle.runtime.prerequisites(target, creating=True)
            versions = self.lifecycle.runtime.tools(target)
            listener_available(target)
        with failure.phase("cached-node-image", "missing-prerequisite"):
            self.cached_image(target)

        with failure.phase("physical-admission", "invalid-configuration"):
            provenance = self.lifecycle.source_identity(target)
            self.lifecycle.runtime.command(
                target, ["docker", "--context", target.docker_context, "network", "inspect", "kind"]
            )
            if any(
                artifact_path(target, suffix).exists()
                for suffix in ("bootstrap.json", "bootstrap.pending", "bounded-docker")
            ):
                raise ValueError("Prior bootstrap evidence exists; use a distinct absent target")
            if self.commands.remaining_timeout(15) < 15:
                raise ValueError("Insufficient deadline for physical daemon proof")
            stores = self.physical_engine(target, endpoint)
            if target.name in self.lifecycle.runtime.clusters(target):
                raise failure.Failure({"category": "identity-mismatch", "phase": "target-absence"})
            verify_stores(request, None, stores)
            if self.commands.remaining_timeout(30) < 30:
                raise ValueError("Insufficient deadline for fresh host observation")
            observation = host.observe(request, expected_host_id=expected_host_id)
            verify_stores(request, observation, stores)
            decision = host_admission.evaluate(
                request, observation, host_id=host.host_id(), now=int(time.time())
            )
            if not decision["admitted"]:
                raise ValueError("Fresh physical host admission refused")
            self.commands.remaining_timeout()
        receipt: Document = {
            **self.lifecycle.profiles.identity(target),
            "artifactDigest": request["artifactDigest"],
            "sourceProvenance": provenance,
            "nodeImage": self.lifecycle.profiles.load_profile(name=target.profile)["nodeImage"],
            "toolVersions": versions,
            "admission": decision,
            "memoryAccountIdentities": {
                item["id"]: observation["memory"][item["id"]].get("cgroupId")
                for item in request["memory"]
                if "cgroup" in item
            },
            "stage": "pre-cilium",
            "phase": "creating",
            "lastCompletedPhase": "ownership-reservation",
            "installedAcceptance": False,
            "coldBootstrapQualified": False,
            "startedAt": int(time.time()),
            "nodes": [],
            "failure": None,
        }
        return endpoint, receipt

    def _create(
        self, target: Target, request: Document, expected_host_id: str, *, qualification: bool
    ) -> Document:
        endpoint, receipt = self._admit(target, request, expected_host_id)
        directory = artifact_path(target, "bounded-docker")
        monitor = HostMonitor()
        with failure.phase("ownership-reservation", "identity-mismatch"):
            record = self.lifecycle.state.reserve(target, endpoint)
        receipt["nonce"] = record["nonce"]
        try:
            self._launch(target, request, record, receipt, monitor)
            receipt.update(phase="pre-cilium-allocatable", coldBootstrapQualified=qualification)
            return receipt
        except BaseException as error:  # noqa: BLE001  Keep private provider output out of failure receipts.
            safe_failure = failure.evidence(error, "adapter-prepare", "missing-prerequisite")
            # A failed publication may already be visible. Never overwrite that evidence.
            if safe_failure["phase"] != "ownership-publication":
                record["phase"] = "partial"
                self.lifecycle.state.save(target, record)
            receipt.update(phase="partial", failure=safe_failure)
            raise failure.Failure(safe_failure) from None
        finally:
            monitor.record(receipt)
            # The shim independently retained immutable IDs before start even if kind failed.
            if directory.exists():
                receipt["nodes"] = bounded_docker.read_journals(directory)
            write_receipt(target, receipt)

    @contextmanager
    def network_operation(self, target: Target) -> Iterator[None]:
        """Serialize continuation and removal on the owned local target."""
        import fcntl

        self.lifecycle.state.load(target)
        path = artifact_path(target, "network.lock")
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_size != 0
                or info.st_mode & 0o077
                or info.st_nlink != 1
                or info.st_uid != os.geteuid()
            ):
                raise ValueError("Unexpected private target lock")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError(
                    "Another network or removal operation holds the target lock"
                ) from None
            yield
        finally:
            os.close(descriptor)

    def network_bootstrap(
        self,
        target: Target,
        request: Document,
        expected_host_id: str,
        *,
        retained_growth_bytes: int = 0,
    ) -> tuple[Document, list[Document]]:
        """Re-admit the network stage against this exact disposable cold bootstrap."""

        owner, receipt = self._retained(target, request, expected_host_id)
        previous = receipt["admission"]
        journals = bounded_docker.read_journals(artifact_path(target, "bounded-docker"))
        verify_journals(target, owner, journals)
        if (
            journals != receipt.get("nodes")
            or {item["name"]: item["id"] for item in journals} != owner["nodeIds"]
        ):
            raise ValueError("Cold-bootstrap node journals changed")
        self.check_allocatable(receipt["allocatable"], target, owner["incarnation"])
        current, cgroups = self.node_observations(target, journals)
        if any(
            current[name][field] != receipt["kernelEvidence"][name][field]
            for name in current
            for field in ("cgroupIdentity", "startedAt")
        ):
            raise ValueError("Bounded node lifetime changed after cold bootstrap")
        continuation_request = self._continuation(target, request, cgroups, retained_growth_bytes)
        stores = self.physical_engine(target, owner["endpoint"])
        verify_stores(request, None, stores)
        if self.commands.remaining_timeout(30) < 30:
            raise TimeoutError("Insufficient deadline for fresh network admission")
        observed = host.observe(continuation_request, expected_host_id=expected_host_id)
        verify_stores(request, observed, stores)
        memory_identities = {
            **receipt["memoryAccountIdentities"],
            **{
                f"bounded-{item['role']}": current[item["name"]]["cgroupIdentity"]
                for item in journals
            },
        }
        if any(
            observed["memory"][key].get("cgroupId") != value
            for key, value in memory_identities.items()
        ):
            raise ValueError("Network admission memory account lifetime changed")
        decision = host_admission.evaluate(
            continuation_request, observed, host_id=host.host_id(), now=int(time.time())
        )
        if not decision["admitted"] or {
            item["filesystemId"] for item in decision["filesystems"]
        } != {item["filesystemId"] for item in previous["filesystems"]}:
            raise ValueError("Fresh network host admission refused or physical stores changed")
        tooling_metrics(continuation_request)
        return {**receipt, "networkAdmission": decision}, journals

    def _retained(
        self, target: Target, request: Document, expected_host_id: str
    ) -> tuple[Document, Document]:
        if (
            target.profile != MINIMAL_PROFILE
            or target.https_port is None
            or not target.consumer.startswith("qual-")
        ):
            raise ValueError(
                "Network qualification requires a disposable minimal-demo target with a reviewed HTTPS listener"
            )
        validate_request(target, request, self.source_digest())
        owner = self.lifecycle.state.load(target)
        receipt: Document = json.loads(
            isolated.read_bounded(artifact_path(target, "bootstrap.json"))
        )
        previous = receipt.get("admission", {})
        if (
            owner["phase"] != "provisioned"
            or any(
                receipt.get(key) != value
                for key, value in self.lifecycle.profiles.identity(target).items()
            )
            or receipt.get("nonce") != owner["nonce"]
            or receipt.get("stage") != "pre-cilium"
            or receipt.get("phase") != "pre-cilium-allocatable"
            or receipt.get("coldBootstrapQualified") is not True
            or receipt.get("artifactDigest") != request["artifactDigest"]
            or previous.get("requestDigest") != admission.digest(request)
            or previous.get("hostId") != expected_host_id
            or previous.get("admitted") is not True
        ):
            raise ValueError(
                "Network continuation requires the exact successful cold-bootstrap receipt"
            )
        if host.host_id() != expected_host_id:
            raise ValueError("Host boot identity changed after cold bootstrap")
        self.lifecycle.owned(target, require_ready=False)
        return owner, receipt

    def check_allocatable(self, result: Document, target: Target, incarnation: str) -> None:
        """Compare the live envelope with the same profile used to configure kubelet."""
        expected = self.lifecycle.profiles.scheduler_envelopes(target)
        if (
            result.get("cluster") != target.name
            or result.get("incarnation") != incarnation
            or {
                role: node.get("schedulerEnvelope")
                for role, node in result.get("nodes", {}).items()
            }
            != expected
        ):
            raise ValueError("Observed allocatable differs from the candidate envelope")

    def configure_capacity(self, target: Target, timeout: int) -> Document:
        """Reuse reconciliation under the same deadline and owned subprocess cleanup."""

        with isolated.deadline(timeout):
            return Repair(self.lifecycle).configure(target)

    def node_metrics(self, target: Target, journals: list[Document]) -> Document:
        """Resolve lifetime evidence only for the original journaled instances."""
        return self.node_observations(target, journals)[0]

    def node_observations(
        self, target: Target, journals: list[Document]
    ) -> tuple[Document, dict[str, Path]]:
        """Return verified node lifetimes and their exact cgroup paths for peak collection."""
        result = {}
        cgroups = {}
        for journal in journals:
            node = self.lifecycle.runtime.inspect_node(target, journal["id"], journal["name"])
            self.lifecycle.runtime.verify_nodes({journal["name"]: node}, profile=target.profile)
            data = json.loads(
                self.lifecycle.runtime.command(
                    target,
                    [
                        "docker",
                        "--context",
                        target.docker_context,
                        "inspect",
                        "--format",
                        '{"pid":{{.State.Pid}},"running":{{.State.Running}},"restarts":{{.RestartCount}},"startedAt":{{json .State.StartedAt}}}',
                        journal["id"],
                    ],
                )
            )
            if not data["running"] or data["restarts"] != 0 or data["pid"] <= 0:
                raise ValueError("Fresh node lifetime is incomplete or restarted")
            lines = Path(f"/proc/{data['pid']}/cgroup").read_text().splitlines()
            instant = (
                datetime.fromisoformat(data["startedAt"].replace("Z", "+00:00")).timestamp()
                * 1_000_000_000
            )
            if (
                not journal["startRequestedAt"] - 1_000_000
                <= instant
                <= journal["startCompletedAt"] + 1_000_000
            ):
                raise ValueError("Container start lifetime differs from first journaled start")
            paths = [line[4:] for line in lines if line.startswith("0::/")]
            relative_path = Path(paths[0]) if len(paths) == 1 else Path()
            parts = relative_path.parts
            scope = f"docker-{journal['id']}.scope"
            if relative_path.is_absolute() or parts.count(scope) != 1 or ".." in parts:
                raise ValueError("Cannot bind physical node cgroup to immutable container")
            # systemd can move the node's PID 1 into init.scope. The parent Docker
            # scope enforces the node budget and includes kubelet/CRI descendants.
            path = host.CGROUP_ROOT.joinpath(*parts[: parts.index(scope) + 1])
            cgroups[journal["name"]] = path
            memory = self.lifecycle.profiles.load_profile(name=target.profile)["nodes"][
                journal["role"]
            ]["memoryBytes"]
            if node["swap"] != memory:
                raise ValueError("Node swap cap differs")
            result[journal["name"]] = {
                **kernel_metrics(path, memory),
                "id": journal["id"],
                "startedAt": data["startedAt"],
            }
        return result, cgroups

    def physical_engine(self, target: Target, endpoint: str) -> dict[str, list[Path]]:
        """Bind Docker and containerd storage to native daemon processes."""
        if not endpoint.startswith("unix://"):
            raise ValueError("Native Unix Docker socket required")
        socket_path = endpoint.removeprefix("unix://")
        pid = peer(socket_path)
        if pid == 1:
            # systemd's activated listener retains PID1 credentials. Bind the selected
            # listener inode to the service MainPID rather than trusting the service name.
            pid = int(
                self.lifecycle.runtime.command(
                    target, ["systemctl", "show", "docker.service", "--property=MainPID", "--value"]
                ).strip()
            )
            inodes = {
                row.split()[6]
                for row in Path("/proc/net/unix").read_text().splitlines()[1:]
                if len(row.split()) == 8
                and Path(row.split()[7]).resolve() == Path(socket_path).resolve()
            }
            owned = {os.readlink(path) for path in Path(f"/proc/{pid}/fd").iterdir()}
            if not inodes or not any(f"socket:[{inode}]" in owned for inode in inodes):
                raise ValueError("Cannot bind activated Docker listener to native daemon")
        args = native_process(pid, "dockerd")
        info = json.loads(
            self.lifecycle.runtime.command(
                target,
                ["docker", "--context", target.docker_context, "info", "--format", "{{json .}}"],
            )
        )
        validate_engine(info)
        if any(
            "rootless" in option or "userns" in option for option in info.get("SecurityOptions", [])
        ) or any(info.get(key) for key in ("HttpProxy", "HttpsProxy")):
            raise ValueError("Rootless, userns and proxy Docker paths unsupported")
        root = host.ordinary_path(info["DockerRootDir"])
        stores = {"runtime": root, "images": root, "retained": root}
        if info["Driver"] == "overlayfs":
            containerd_socket = option(
                args, "--containerd", "/var/run/docker/containerd/containerd.sock"
            )
            containerd_args = native_process(peer(containerd_socket), "containerd")
            config = Path(
                option(
                    containerd_args,
                    "--config",
                    option(containerd_args, "-c", "/etc/containerd/config.toml"),
                )
            )
            data = tomllib.loads(config.read_text()) if config.exists() else {}
            if data.get("imports"):
                raise ValueError("Imported containerd store configuration unsupported")
            stores["images"] = host.ordinary_path(
                option(containerd_args, "--root", str(data.get("root", "/var/lib/containerd")))
            )
        for path in stores.values():
            host.physical_filesystem(path)
        return {
            "runtime": [root, stores["images"]],
            "images": [stores["images"]],
            "retained": [root],
        }

    def down(self, target: Target, confirmation: str | None) -> Document:
        """Remove only confirmed journal identities while preserving evidence."""
        if confirmation != target.name:
            raise ValueError("Deletion requires exact --confirm-delete target name")
        if target.profile != MINIMAL_PROFILE:
            raise ValueError("Dedicated removal requires minimal-demo profile")
        with isolated.deadline(180):
            if target.https_port is not None:
                with self.network_operation(target):
                    return self._down(target)
            return self._down(target)

    def _down(self, target: Target) -> Document:
        """Delete only immutable journal IDs; API absence does not invalidate partial ownership."""

        owner = self.lifecycle.state.load(target)
        if self.lifecycle.runtime.prerequisites(target) != owner["endpoint"]:
            raise ValueError("Docker endpoint changed")
        directory = artifact_path(target, "bounded-docker")
        journals = bounded_docker.read_journals(directory)
        self._verify_partial(target, owner, directory, journals)
        recorded = {item["id"] for item in journals}
        present = set(
            self.lifecycle.runtime.command(
                target,
                [
                    "docker",
                    "--context",
                    target.docker_context,
                    "ps",
                    "--all",
                    "--no-trunc",
                    "--filter",
                    f"label=io.x-k8s.kind.cluster={target.name}",
                    "--format",
                    "{{.ID}}",
                ],
            ).splitlines()
        )
        if not present.issubset(recorded):
            raise ValueError("Unrecorded container exists; refusing adoption or removal")
        # Preflight every survivor before the first destructive command.
        for item in journals:
            if item["id"] in present:
                node = self.lifecycle.runtime.inspect_node(target, item["id"], item["name"])
                if node["id"] != item["id"]:
                    raise ValueError("Immutable removal identity mismatch")
        owner["phase"] = "deleting"
        self.lifecycle.state.save(target, owner)
        for item in journals:
            if item["id"] in present:
                self.lifecycle.runtime.command(
                    target,
                    [
                        "docker",
                        "--context",
                        target.docker_context,
                        "rm",
                        "--force",
                        "--volumes",
                        item["id"],
                    ],
                )
        remaining = self.lifecycle.runtime.command(
            target,
            [
                "docker",
                "--context",
                target.docker_context,
                "ps",
                "--all",
                "--filter",
                f"label=io.x-k8s.kind.cluster={target.name}",
                "--format",
                "{{.ID}}",
            ],
        )
        if remaining.strip():
            raise ValueError("Target containers remain; retain deletion evidence")
        receipt: Document = json.loads(
            isolated.read_bounded(artifact_path(target, "bootstrap.json"))
        )
        receipt.update(phase="removed", coldBootstrapQualified=False, removedAt=int(time.time()))
        write_receipt(target, receipt)
        # Keep owner/config and receipts as a tombstone. Requalification uses a new name.
        return receipt

    def _bind_nodes(
        self, target: Target, record: Document, receipt: Document, directory: Path
    ) -> list[Document]:
        journals = bounded_docker.read_journals(directory)
        verify_journals(target, record, journals)
        receipt["nodes"] = journals
        self.lifecycle.runtime.verify_context(target)
        nodes = self.lifecycle.runtime.node_identity(target)
        ids = {item["name"]: item["id"] for item in journals}
        if {name: node["id"] for name, node in nodes.items()} != ids:
            raise ValueError("Created node identities differ from prestart journals")
        record.update(
            nodeIds=ids,
            incarnation=self.lifecycle.runtime.incarnation(target),
            phase="provisioned",
        )
        with failure.phase("ownership-publication", "dependency-failure"):
            self.lifecycle.state.save(target, record)
        receipt["lastCompletedPhase"] = "node-identity-verified"
        return journals

    def _verify_lifetime(
        self, target: Target, request: Document, receipt: Document, initial: Document
    ) -> None:
        final = self.node_metrics(target, receipt["nodes"])
        if any(
            initial[name]["cgroupIdentity"] != final[name]["cgroupIdentity"]
            or initial[name]["startedAt"] != final[name]["startedAt"]
            for name in initial
        ):
            raise ValueError("Node cgroup lifetime changed during qualification")
        receipt["kernelEvidence"] = final
        receipt["toolingEvidence"] = tooling_metrics(request)
        final_memory = host.memory_observation(request)
        if any(
            final_memory[item["id"]].get("cgroupId")
            != receipt["memoryAccountIdentities"][item["id"]]
            for item in request["memory"]
            if "cgroup" in item
        ):
            raise ValueError("Admitted memory account lifetime changed")

    def _launch(
        self,
        target: Target,
        request: Document,
        record: Document,
        receipt: Document,
        monitor: HostMonitor,
    ) -> None:
        with failure.phase("adapter-prepare", "missing-prerequisite"):
            write_receipt(target, receipt)
            monitor.floor.append(host.mem_available())
            overlay = self.docker.prepare(
                target, record["nonce"], artifact_path(target, "bounded-docker")
            )
            receipt["lastCompletedPhase"] = "adapter-prepared"
        with failure.phase("kind-create", "dependency-failure"):
            monitor.sampler.start()
            run_kind(target, overlay, self.commands.remaining_timeout(600))
            receipt["lastCompletedPhase"] = "kind-created"
        with failure.phase("node-identity", "identity-mismatch"):
            journals = self._bind_nodes(
                target, record, receipt, artifact_path(target, "bounded-docker")
            )
        with failure.phase("capacity-reconciliation", "dependency-failure"):
            initial = self.node_metrics(target, journals)
            # Reconciliation restarts kubelet only; it never restarts the enclosing cgroup.
            receipt["allocatable"] = self.configure_capacity(
                target, self.commands.remaining_timeout(280)
            )
            self.check_allocatable(receipt["allocatable"], target, record["incarnation"])
            receipt["lastCompletedPhase"] = "allocatable-verified"
        with failure.phase("lifetime-verification", "identity-mismatch"):
            self._verify_lifetime(target, request, receipt, initial)
            monitor.finish()
            if monitor.sampler.is_alive():
                raise TimeoutError("Host sampler did not stop")
            if (
                host.host_id() != receipt["admission"]["hostId"]
                or time.monotonic() - monitor.started > 900
                or self.source_digest() != receipt["artifactDigest"]
                or min(monitor.floor) < 4 * admission.GIB
            ):
                raise ValueError("Host lifetime or total bootstrap duration exceeded")
            self.commands.remaining_timeout()

    def _continuation(
        self,
        target: Target,
        request: Document,
        cgroups: dict[str, Path],
        retained_growth_bytes: int,
    ) -> Document:
        if (
            type(retained_growth_bytes) is not int
            or not 0 <= retained_growth_bytes <= admission.GIB
        ):
            raise ValueError("Continuation may reserve at most one disposable 1Gi retained claim")
        retained_accounts = [
            item
            for item in request["disk"]
            if item["category"] == "retained" and item["limitBytes"]
        ]
        if retained_growth_bytes and (
            len(retained_accounts) != 1
            or retained_accounts[0]["limitBytes"] < retained_growth_bytes
        ):
            raise ValueError(
                "Disposable retained claim requires one reviewed retained disk account"
            )
        return {
            **request,
            "memory": [
                *(item for item in request["memory"] if item["kind"] != "workload"),
                *(
                    {
                        "id": f"bounded-{role}",
                        "kind": "workload",
                        "cgroup": str(cgroups[f"{target.name}-{role}"]),
                        "limitBytes": budget["memoryBytes"],
                    }
                    for role, budget in self.lifecycle.profiles.load_profile(name=target.profile)[
                        "nodes"
                    ].items()
                ),
            ],
            # Cold admission already charged staging and retained allocations. The
            # Controllers require pre-staged images. Only the storage continuation
            # spends the neutral claim reservation from the reviewed retained budget.
            "disk": [
                {**item, "limitBytes": retained_growth_bytes if item in retained_accounts else 0}
                if item["category"] in {"images", "retained"}
                else item
                for item in request["disk"]
            ],
        }

    def _verify_partial(
        self, target: Target, owner: Document, directory: Path, journals: list[Document]
    ) -> None:
        names = {f"{target.name}-{role}" for role in ("control-plane", "worker")}
        if any(
            item.get("name") not in names
            or item.get("target") != target.name
            or item.get("nonce") != owner["nonce"]
            for item in journals
        ):
            raise ValueError("Foreign partial receipt")
        if any(
            not (directory / f"{claim.stem}.json").exists() for claim in directory.glob("*.claim")
        ):
            raise ValueError(
                "Uncertain Docker create lacks immutable ID; explicit diagnosis required"
            )
