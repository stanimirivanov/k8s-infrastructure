"""Operate one explicitly identified consumer cluster."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from ._profile import MINIMAL_PROFILE, NETWORK_PROFILES, TRANSITION_TEST_PROFILE, Profiles, Target
from ._removal import Removal
from ._runtime import Runtime
from ._state import State


def require_legacy_lifecycle(target: Target) -> None:
    """Require a profile supported by the ordinary lifecycle."""
    if target.profile == MINIMAL_PROFILE:
        raise ValueError(
            "minimal-demo requires scripts.minimal_bootstrap; generic lifecycle refused"
        )


@dataclass
class Lifecycle:
    """Coordinate verified ownership, creation, readiness and recovery."""

    profiles: Profiles
    runtime: Runtime
    state: State
    configure: Callable[[Target], object]
    listener: Callable[[Target], None]
    install: Callable[[Target], None]

    def __post_init__(self) -> None:
        if self.runtime.profiles is not self.profiles or self.state.profiles is not self.profiles:
            raise ValueError("Isolated operations must share the selected profile source")

    def owned(self, target: Target, *, require_ready: bool = True) -> dict[str, Any]:
        """Verify the context, node IDs and incarnation before mutation."""
        record = self.state.load(target)
        if require_ready and record["phase"] != "ready":
            raise ValueError(
                "Consumer creation is incomplete; inspect retained state before recovery"
            )
        if self.runtime.prerequisites(target) != record["endpoint"]:
            raise ValueError("Docker endpoint changed for the selected consumer")
        if target.name not in self.runtime.clusters(target):
            raise ValueError("Owned consumer cluster is missing; no automatic replacement")
        nodes = self.runtime.node_identity(target)
        if {name: node["id"] for name, node in nodes.items()} != record["nodeIds"]:
            raise ValueError("Consumer node containers changed; refusing adoption")
        self.runtime.verify_context(target)
        if not record["incarnation"] or self.runtime.incarnation(target) != record["incarnation"]:
            raise ValueError("Cluster incarnation changed or remains unobserved")
        if require_ready:
            self.runtime.verify_nodes(nodes, profile=target.profile)
        return record

    def observe(self, target: Target, *, wait: bool = False) -> dict[str, Any]:
        """Return public readiness and capacity metadata."""
        require_legacy_lifecycle(target)
        nodes = self.runtime.read_readiness(target, wait=wait)
        self.runtime.kubectl(
            target,
            ["-n", "kube-system", "rollout", "status", "deployment/coredns", "--timeout=60s"],
        )
        return {
            **self.profiles.identity(target),
            "incarnation": self.runtime.incarnation(target),
            "kubeconfigReference": str(target.path("kubeconfig")),
            **self.source_identity(target),
            "toolVersions": self.runtime.tools(target),
            "nodeAllocatable": nodes,
            "containerBudgets": self.profiles.load_profile(name=target.profile)["nodes"],
            "baseReadiness": "observed",
            **(
                {
                    "testOnly": True,
                    "qualificationScope": "disposable memory-transition protocol only",
                }
                if target.profile == TRANSITION_TEST_PROFILE
                else {}
            ),
            "capabilitiesNotQualified": [
                "shared-host performance isolation",
                "network policy",
                "trusted ingress",
                "Argo CD/Workflows",
                "persistent storage/database",
                "backup/restore",
                "consumer workload acceptance",
                *(
                    ["full-installation capacity and performance"]
                    if target.profile in {"isolated-network-full-local", TRANSITION_TEST_PROFILE}
                    else []
                ),
            ],
        }

    def source_identity(self, target: Target) -> dict[str, Any]:
        """Read provenance only from a Git checkout at the provider root.

        The caller supplies provenance for a provider extracted from an
        archive, even when the destination is inside a Git checkout.
        """
        missing = {
            "providerRevision": None,
            "providerDirty": None,
            "sourceBinding": "caller-required",
        }
        if not (self.profiles.root / ".git").exists():
            return missing
        try:
            revision = self.runtime.command(
                target, ["git", "-C", str(self.profiles.root), "rev-parse", "HEAD"]
            ).strip()
            dirty = bool(
                self.runtime.command(
                    target, ["git", "-C", str(self.profiles.root), "status", "--porcelain"]
                ).strip()
            )
            return {
                "providerRevision": revision,
                "providerDirty": dirty,
                "sourceBinding": "git-observed",
            }
        except (OSError, ValueError):
            return missing

    def create(self, target: Target) -> dict[str, Any]:
        """Create only an absent target and preserve partial evidence."""
        require_legacy_lifecycle(target)
        endpoint = self.runtime.prerequisites(target, creating=True)
        self.runtime.tools(target)
        if target.name in self.runtime.clusters(target):
            raise ValueError("Named consumer cluster already exists; refusing adoption")
        if target.profile in NETWORK_PROFILES:
            self.listener(target)
        record = self.state.reserve(target, endpoint)
        try:
            self.runtime.command(
                target,
                [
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
                    # Custom-CNI nodes need Cilium before the Ready gate.
                    "0s" if target.profile in NETWORK_PROFILES else "300s",
                    "--retain",
                ],
            )
            self.runtime.verify_context(target)
            nodes = self.runtime.node_identity(target)
            record["nodeIds"] = {name: node["id"] for name, node in nodes.items()}
            record["incarnation"] = self.runtime.incarnation(target)
            record["phase"] = "provisioned"
            self.state.save(target, record)
            budgets = self.profiles.load_profile(name=target.profile)["nodes"]
            for node in nodes.values():
                budget = budgets[node["role"]]
                self.runtime.command(
                    target,
                    [
                        "docker",
                        "--context",
                        target.docker_context,
                        "update",
                        "--cpus",
                        str(budget["cpus"]),
                        "--memory",
                        str(budget["memoryBytes"]),
                        "--memory-swap",
                        str(budget["memoryBytes"]),
                        "--pids-limit",
                        "2048",
                        node["id"],
                    ],
                )
            self.runtime.verify_nodes(self.runtime.node_identity(target), profile=target.profile)
            self.configure(target)
            if target.profile in NETWORK_PROFILES:
                self.install(target)
            return self.finish_creation(target, record)
        except Exception:
            record["phase"] = "partial"
            self.state.save(target, record)
            raise

    def finish_creation(self, target: Target, record: dict[str, Any]) -> dict[str, Any]:
        """Mark ready after CNI bootstrap and base readiness checks."""
        self.runtime.kubectl(
            target, ["wait", "--for=condition=Ready", "nodes", "--all", "--timeout=300s"]
        )
        result = self.observe(target, wait=True)
        record["phase"] = "ready"
        self.state.save(target, record)
        return result

    def health(self, target: Target) -> dict[str, Any]:
        """Observe readiness after verifying ownership."""
        require_legacy_lifecycle(target)
        self.owned(target)
        return self.observe(target)

    def ensure(self, target: Target) -> dict[str, Any]:
        """Reuse a healthy owned target or create an absent one."""
        require_legacy_lifecycle(target)
        self.runtime.prerequisites(target)
        existing = target.name in self.runtime.clusters(target)
        has_state = target.path("owner.json").exists()
        if existing and has_state:
            return self.health(target)
        if existing or any(
            target.path(suffix).exists() for suffix in ("owner.json", "kubeconfig", "kind.yaml")
        ):
            raise ValueError("Incomplete or foreign consumer identity; refusing adoption/repair")
        return self.create(target)

    def down(self, target: Target, confirmation: str | None) -> None:
        """Permanently remove only the explicitly confirmed owned target."""
        require_legacy_lifecycle(target)
        Removal(
            name=target.name,
            context=target.docker_context,
            path=target.path,
            load=partial(self.state.load, target, final_cleanup=True),
            authorize=partial(self.owned, target, require_ready=False),
            save=partial(self.state.save, target),
            endpoint=partial(self.runtime.prerequisites, target),
            clusters=partial(self.runtime.clusters, target),
            command=partial(self.runtime.command, target),
            inspect=partial(self.runtime.inspect_node, target),
        ).down(confirmation)
