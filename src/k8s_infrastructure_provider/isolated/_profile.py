"""Validate identity and profiles for isolated local kind."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import yaml

from .. import records  # noqa: TID252  Use selected archive custody rules.
from ..perfeng import compat as perfeng  # noqa: TID252  Use the selected archive.

# Network profiles share the CNI release and a loopback listener.
MINIMAL_PROFILE = "minimal-demo"
TRANSITION_TEST_PROFILE = "isolated-network-transition-test-local"
NETWORK_PROFILES = (
    "isolated-network-local",
    "isolated-network-full-local",
    TRANSITION_TEST_PROFILE,
)
# Each row pins engine minimum, control plane and worker in (CPUs, GiB).
_BUDGETS = {
    "isolated-local": ((4, 12), (1, 2), (2, 4)),
    "isolated-argo-local": ((4, 12), (2, 4), (2, 4)),
    "isolated-network-local": ((4, 12), (2, 4), (2, 4)),
    "isolated-network-full-local": ((8, 24), (4, 6), (4, 14)),
    TRANSITION_TEST_PROFILE: ((4, 14), (2, 5), (2, 5)),
    MINIMAL_PROFILE: ((4, 14), (2, 4), (2, 8)),
}
PROFILES = tuple(_BUDGETS)
_STATE_FILES = ("owner.json", "kind.yaml", "kubeconfig", "transition.json", "transition.lock")
LABEL = "k8s-infrastructure.io/consumer"


def _resources(budget: tuple[int, int]) -> dict[str, int]:
    cpus, gib = budget
    return {"cpus": cpus, "memoryBytes": gib * 1024**3}


@dataclass(frozen=True)
class Target:
    """Bind the consumer, local Docker context and private state."""

    consumer: str
    docker_context: str
    state_root: Path
    profile: str = "isolated-local"
    https_port: int | None = None

    def __post_init__(self) -> None:
        if self.profile not in PROFILES:
            raise ValueError("Unknown reviewed isolated consumer profile")
        if self.profile == TRANSITION_TEST_PROFILE and not self.consumer.startswith("qual-"):
            raise ValueError("Transition test profile requires a disposable qual- consumer")
        if self.profile in NETWORK_PROFILES or (
            self.profile == MINIMAL_PROFILE and self.https_port is not None
        ):
            if type(self.https_port) is not int or not 1024 <= self.https_port <= 65535:
                raise ValueError("Networking profile requires explicit HTTPS host port 1024-65535")
        elif self.https_port is not None:
            raise ValueError("Existing profiles do not accept an HTTPS listener or CNI change")
        validate_consumer(self.consumer)
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", self.docker_context):
            raise ValueError("Explicit named Docker context required")
        try:
            root = perfeng.normalize_state_root(self.state_root)
            if self.state_root.resolve(strict=True) != root:
                raise ValueError("Redirected local state is not allowed")
        except (RuntimeError, ValueError, OSError):
            raise ValueError(
                "Use an existing ordinary directory without links, owned by you with mode 0700."
            ) from None
        object.__setattr__(self, "state_root", root)

    @contextmanager
    def mutation(self) -> Iterator[None]:
        """Serialize writers on the stable root, even before reservation and after unlink."""
        self.check_state()
        descriptor = os.open(self.state_root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError(
                    "State root lock busy; inspect the active operation before retrying"
                ) from None
            if not os.path.samestat(os.fstat(descriptor), self.check_state()):
                raise ValueError("State directory changed; inspect original private state")
            yield
        finally:
            os.close(descriptor)

    @property
    def name(self) -> str:
        return f"{self.consumer}-local"

    @property
    def context(self) -> str:
        return f"kind-{self.name}"

    @property
    def directory(self) -> Path:
        return self.state_root / ".local"

    @property
    def release_cache(self) -> records.ReleaseStore | None:
        """Limit staged input selection to the disposable pilot."""
        if self.profile != "isolated-network-local":
            return None
        return records.ReleaseStore.selected(self.state_root)

    def path(self, suffix: str) -> Path:
        """Resolve a known private file without following redirects."""
        if suffix not in _STATE_FILES:
            raise ValueError("Unknown consumer state path")
        self.check_state()
        return self.directory / f"{self.name}.{suffix}"

    def check_state(self) -> os.stat_result:
        """Check the entire selection before using any companion or mutating state."""
        root = records.private(self.state_root, directory=True)
        if os.path.lexists(self.directory):
            records.private(self.directory, directory=True)
            for suffix in _STATE_FILES:
                path = self.directory / f"{self.name}.{suffix}"
                if os.path.lexists(path):
                    records.private(path)
        return root


def validate_consumer(consumer: str) -> None:
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", consumer):
        raise ValueError("Consumer must be a lowercase slug")
    if len(consumer) > 32 or consumer in {"perfeng", "perfeng-local"}:
        raise ValueError("Reserved or oversized consumer identity")


@dataclass(frozen=True)
class RegisteredKindTarget:
    """Select a registered kind delegation target and its connection.

    An opted-in recovery qualification target carries its approved native
    delegation audit policy and the Docker endpoint used to verify it.
    """

    consumer: str
    name: str
    registration: str | None = None
    kube_system_uid: str | None = None
    provider_revision: str | None = None
    evidence: Path | None = None
    kubeconfig: Path | None = None
    docker_host: str = ""
    delegation_audit_policy: Path | None = None

    def __post_init__(self) -> None:
        validate_consumer(self.consumer)
        if not re.fullmatch(r"[a-z](?:[a-z0-9-]{0,47}[a-z0-9])?", self.name):
            raise ValueError("Select the exact registered kind cluster name")

    @property
    def context(self) -> str:
        return f"kind-{self.name}"

    def reviewed_identity(self) -> dict[str, str]:
        """Return the identity supplied by the locked registered launcher."""
        if self.registration is None or self.kube_system_uid is None:
            raise ValueError("Reviewed Job target requires a registration and kube-system UID")
        return {
            "registration": self.registration,
            "clusterName": self.name,
            "kubeSystemUid": self.kube_system_uid,
        }

    @property
    def directory(self) -> Path:
        if self.evidence is None:
            raise ValueError("No registered delegation evidence directory selected")
        return self.evidence

    def path(self, suffix: str) -> Path:
        if suffix != "kubeconfig" or self.kubeconfig is None:
            raise ValueError("No registered delegation kubeconfig selected")
        return self.kubeconfig


DelegationTarget = Target | RegisteredKindTarget


class Capacity(Protocol):
    """Use the caller's reviewed capacity policy without acquiring a cluster."""

    @property
    def POLICY(self) -> str: ...
    def envelope(self, budget: dict[str, Any]) -> dict[str, int]: ...
    def verify_allocatable(
        self, status: dict[str, Any], budget: dict[str, Any]
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class _Selection:
    """Bind the reviewed profiles without acquiring capacity or kubeadm adapters."""

    root: Path
    image: str

    def expected(self, name: str) -> dict[str, Any]:
        """Return the reviewed budget independently of checkout availability."""
        return reviewed_profile(name, self.image)

    def load_profile(
        self, path: Path | None = None, *, name: str = "isolated-local"
    ) -> dict[str, Any]:
        """Load and validate the exact reviewed budget and topology."""
        if name not in PROFILES:
            raise ValueError("Unknown reviewed isolated consumer profile")
        selected = path or self.root / "clusters/local-kind" / name / "profile.yaml"
        value = yaml.safe_load(selected.read_text(encoding="utf-8"))
        expected = self.expected(name)
        try:
            matches = json.dumps(value, sort_keys=True, allow_nan=False) == json.dumps(
                expected, sort_keys=True
            )
        except (TypeError, ValueError):
            matches = False
        if not matches or not isinstance(value, dict):
            raise ValueError("Isolated consumer profile differs from reviewed topology/budgets")
        return value


def validate_configuration(root: Path, image: str) -> None:
    """Check every reviewed isolated topology against the same node image."""
    profiles = _Selection(root, image)
    for name in PROFILES:
        profiles.load_profile(name=name)


@dataclass(frozen=True)
class Profiles(_Selection):
    """Read the selected archive's profiles, independent of the current directory."""

    capacity: Capacity
    kubeadm: Callable[[], str]

    def scheduler_envelopes(self, target: Target) -> dict[str, dict[str, int]]:
        """Resolve each role's Pod capacity in CPU millicores and memory bytes."""
        budgets = self.load_profile(name=target.profile)["nodes"]
        return {role: self.capacity.envelope(budget) for role, budget in budgets.items()}

    def configuration(self, target: Target) -> dict[str, Any]:
        """Render the reviewed kind configuration and loopback ports."""
        return self.render(target, self.load_profile(name=target.profile))

    def render(self, target: Target, profile: dict[str, Any]) -> dict[str, Any]:
        """Render the already validated profile for an offline preview."""
        result = kind_configuration(target, profile)
        if target.https_port is not None and target.profile == MINIMAL_PROFILE:
            result["nodes"][0]["kubeadmConfigPatches"] = [self.kubeadm()]
        return result

    def identity(self, target: DelegationTarget) -> dict[str, str]:
        """Bind the parsed profile and configuration to target identity."""
        if isinstance(target, RegisteredKindTarget):
            result = {
                "format": "registered-kind-delegation.v1",
                "consumer": target.consumer,
                "name": target.name,
                "context": target.context,
                "profile": (
                    "kind-recovery-qualification"
                    if target.delegation_audit_policy
                    else "kind-baseline"
                ),
            }
            if target.registration is not None:
                result["target"] = target.registration
            return result
        return isolated_identity(target, self.load_profile(name=target.profile))


def reviewed_profile(name: str, image: str) -> dict[str, Any]:
    """Build the expected topology for both checkout validation and wheel preview."""
    engine, control, worker = _BUDGETS[name]
    return {
        "version": 1,
        "profile": name,
        "kindVersion": "v0.31.0",
        "nodeImage": image,
        "minimumEngine": _resources(engine),
        "nodes": {"control-plane": _resources(control), "worker": _resources(worker)},
    }


def kind_configuration(target: Target, profile: dict[str, Any]) -> dict[str, Any]:
    """Render common kind inputs before any minimal-demo kubeadm patches."""
    result: dict[str, Any] = {
        "kind": "Cluster",
        "apiVersion": "kind.x-k8s.io/v1alpha4",
        "name": target.name,
        "networking": {"apiServerAddress": "127.0.0.1"},
        "nodes": [
            {
                "role": role,
                "image": profile["nodeImage"],
                "labels": {LABEL: target.consumer, "k8s-infrastructure.io/role": role},
            }
            for role in profile["nodes"]
        ],
    }
    if target.profile in NETWORK_PROFILES or target.profile == MINIMAL_PROFILE:
        result["networking"] = {
            **result["networking"],
            "disableDefaultCNI": True,
            "kubeProxyMode": "none",
        }
    if target.https_port is not None:
        result["nodes"][1]["extraPortMappings"] = [
            {
                "containerPort": 8443,
                "hostPort": target.https_port,
                "listenAddress": "127.0.0.1",
                "protocol": "TCP",
            }
        ]
    return result


def isolated_identity(target: Target, profile: dict[str, Any]) -> dict[str, str]:
    """Bind the owner to the reviewed profile and explicit local inputs."""
    encoded = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    result = {
        "format": "isolated-local-owner.v1",
        "consumer": target.consumer,
        "name": target.name,
        "context": target.context,
        "dockerContext": target.docker_context,
        "profile": target.profile,
        "profileDigest": f"sha256:{hashlib.sha256(encoded).hexdigest()}",
    }
    if target.https_port is not None:
        result["httpsPort"] = str(target.https_port)
    return result
