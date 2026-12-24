"""Operate one explicitly identified consumer cluster."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from ._preflight import assess_creation
from ._profile import MINIMAL_PROFILE, NETWORK_PROFILES, TRANSITION_TEST_PROFILE, Profiles, Target
from ._removal import Removal
from ._runtime import Runtime, deadline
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
        return self._verify_owner(target, record, check_limits=require_ready)

    def creation_owner(self, target: Target) -> dict[str, Any]:
        """Require a recoverable creation with verified identity and node limits."""
        record = self.state.load(target)
        self._require_creation(record)
        return self._verify_owner(target, record, check_limits=True)

    @staticmethod
    def _require_creation(record: dict[str, Any]) -> None:
        if record["phase"] not in {"provisioned", "partial"} or not (
            record["nodeIds"] and record["incarnation"]
        ):
            raise ValueError(
                "Expected unfinished creation with verified identity; inspect retained state"
            )

    def _verify_owner(
        self, target: Target, record: dict[str, Any], *, check_limits: bool
    ) -> dict[str, Any]:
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
        if check_limits:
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
        with target.mutation():
            if target.path("owner.json").exists():
                raise ValueError("Consumer state exists; inspect the original private owner")
            return self._create(target)

    def _admit(self, target: Target) -> str:
        if target.profile == "isolated-network-local":
            with deadline(90):
                result, endpoint = assess_creation(target, self.runtime, self.listener, locked=True)
            if result["blockers"]:
                raise ValueError(
                    " ".join(f"{key}: {fix}" for key, fix in result["blockers"].items())
                )
            if not endpoint or self.runtime.engine(target) != endpoint:
                raise ValueError("Docker context changed during preflight. Recheck the selection.")
            return endpoint
        endpoint = self.runtime.prerequisites(target, creating=True)
        self.runtime.tools(target)
        if target.name in self.runtime.clusters(target):
            raise ValueError("Named consumer cluster already exists; refusing adoption")
        if target.profile in NETWORK_PROFILES:
            self.listener(target)
        return endpoint

    def _create(self, target: Target) -> dict[str, Any]:
        endpoint = self._admit(target)
        record = self.state.reserve(target, endpoint)
        observed = record.copy()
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
            observed["nodeIds"] = {name: node["id"] for name, node in nodes.items()}
            observed["incarnation"] = self.runtime.incarnation(target)
            observed["phase"] = "provisioned"
        except Exception:
            self.state.save(target, observed | {"phase": "partial"}, expected=record)
            raise
        self.state.save(target, observed, expected=record)
        return self._configure(target, observed, nodes)

    def _configure(
        self, target: Target, record: dict[str, Any], nodes: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            budgets = self.profiles.load_profile(name=target.profile)["nodes"]
            for node in nodes.values():
                budget = budgets[node["role"]]
                self.runtime.update_limits(target, node["id"], budget)
            self.runtime.verify_nodes(self.runtime.node_identity(target), profile=target.profile)
            self.state.require_current(target, record)
            self.configure(target)
            if target.profile in NETWORK_PROFILES:
                self.state.require_current(target, record)
                self.install(target)
            result = self._check_ready(target, record)
        except Exception:
            self.state.save(target, record | {"phase": "partial"}, expected=record)
            raise
        return self._publish_ready(target, record, result)

    def finish_creation(self, target: Target, record: dict[str, Any]) -> dict[str, Any]:
        """Mark ready after CNI bootstrap and base readiness checks."""
        return self._publish_ready(target, record, self._check_ready(target, record))

    def _check_ready(self, target: Target, record: dict[str, Any]) -> dict[str, Any]:
        self._require_creation(record)
        self.state.require_current(target, record)
        self.runtime.kubectl(
            target, ["wait", "--for=condition=Ready", "nodes", "--all", "--timeout=300s"]
        )
        result = self.observe(target, wait=True)
        if result["incarnation"] != record["incarnation"]:
            raise ValueError("Cluster incarnation changed; inspect retained state")
        nodes = self.runtime.node_identity(target)
        if {name: node["id"] for name, node in nodes.items()} != record["nodeIds"]:
            raise ValueError("Node identity changed; inspect retained state")
        return result

    def _publish_ready(
        self, target: Target, record: dict[str, Any], result: dict[str, Any]
    ) -> dict[str, Any]:
        self.state.save(target, record | {"phase": "ready"}, expected=record)
        return result

    def health(self, target: Target) -> dict[str, Any]:
        """Observe readiness after verifying ownership."""
        require_legacy_lifecycle(target)
        self.owned(target)
        return self.observe(target)

    def ensure(self, target: Target) -> dict[str, Any]:
        """Reuse a healthy owned target or create an absent one."""
        require_legacy_lifecycle(target)
        if target.path("owner.json").exists():
            return self.health(target)
        self.runtime.prerequisites(target)
        if target.name in self.runtime.clusters(target) or any(
            target.path(suffix).exists() for suffix in ("kubeconfig", "kind.yaml")
        ):
            raise ValueError("Incomplete or foreign consumer identity; refusing adoption/repair")
        return self.create(target)

    def down(self, target: Target, confirmation: str | None) -> None:
        """Permanently remove only the explicitly confirmed owned target."""
        require_legacy_lifecycle(target)
        removal = Removal(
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
        )
        with target.mutation():
            removal.down(confirmation)
