"""Install and verify Argo CD on the reviewed local substrate."""

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import yaml

from ..perfeng import compat as local_kind  # noqa: TID252  Use the reviewed state-root checks.
from ._controllers import Controllers
from ._selection import Selection


def _report(message: str) -> None:
    sys.stdout.write(message + "\n")


@dataclass(frozen=True)
class _Plan:
    kube: list[str]
    namespace: list[str]
    identity: list[str] | None
    apply: list[str] | None


@dataclass(frozen=True)
class Bootstrap(Selection):
    """Use a dedicated context, a bounded command runner and the selected cluster health check."""

    context: str
    run: Callable[[list[str]], str]
    health: Callable[[Path], None]

    def __post_init__(self) -> None:
        """Do not allow this profile's kubeconfig to be retargeted."""
        if (self.namespace, self.owner, self.context) != (
            "argocd",
            "k8s-infrastructure",
            "kind-perfeng-local",
        ):
            raise ValueError("Invalid Argo CD bootstrap identity")

    def kubectl(self, state_root: Path) -> list[str]:
        """Return a command prefix bound to the dedicated local substrate."""
        return [
            "kubectl",
            "--kubeconfig",
            str(local_kind.kubeconfig(state_root)),
            "--context",
            self.context,
            "--namespace",
            self.namespace,
            "--request-timeout=30s",
        ]

    def _plan(self, action: str, root: Path, state: Path, expected: str | None) -> _Plan:
        if action not in {"bootstrap", "health"}:
            raise ValueError("Unknown Argo CD action")
        self.validate_configuration(root)
        kube = self.kubectl(state)
        identity = apply = None
        if expected is not None:
            if action != "bootstrap" or str(UUID(expected)) != expected:
                raise ValueError("A canonical expected cluster UID is only valid for bootstrap")
            identity = [*kube, "get", "namespace", "kube-system", "-o", "jsonpath={.metadata.uid}"]
        if action == "bootstrap":
            apply = self.apply_command(
                kube, ["-k", str(root / self.BOOTSTRAP)], fresh=expected is not None
            )
        return _Plan(kube, self.namespace_command(kube), identity, apply)

    def commands(
        self,
        action: str,
        root: Path | None = None,
        state_root: Path | None = None,
        *,
        expected_cluster_uid: str | None = None,
    ) -> list[list[str]]:
        """Preview the selected ownership checks, reconciliation and bounded waits."""
        plan = self._plan(
            action, root or self.provider, state_root or self.provider, expected_cluster_uid
        )
        result = [plan.identity] if plan.identity else []
        result.append(plan.namespace)
        if plan.apply:
            result.extend([plan.apply, plan.namespace])
        return [*result, *Controllers.rollout_commands(plan.kube)]

    def execute(
        self,
        action: str,
        root: Path | None = None,
        state_root: Path | None = None,
        *,
        expected_cluster_uid: str | None = None,
    ) -> None:
        """Check cluster and namespace ownership before any write, then verify every controller."""
        state = local_kind.normalize_state_root(state_root or self.provider)
        plan = self._plan(action, root or self.provider, state, expected_cluster_uid)
        self.health(state)
        if plan.identity and self.run(plan.identity).strip() != expected_cluster_uid:
            raise ValueError("Live cluster UID differs from the approved cluster UID")
        self.validate_live_namespace(
            self.run(plan.namespace),
            allow_missing=plan.apply is not None,
            allow_legacy=plan.apply is not None and plan.identity is None,
        )
        if plan.apply:
            self.run(plan.apply)
            self.validate_live_namespace(self.run(plan.namespace))
        Controllers(self.run).wait_for_argocd(plan.kube)
        _report(f"Local Argo CD action completed: {action}")

    def main(self, argv: list[str] | None = None, *, actions: tuple[str, ...]) -> int:
        """Require explicit execution for cluster access."""
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("action", choices=actions)
        parser.add_argument("--execute", action="store_true")
        parser.add_argument("--state-root", type=Path, default=self.provider)
        parser.add_argument(
            "--expected-cluster-uid", help="Approved kube-system UID for a fresh cluster"
        )
        args = parser.parse_args(argv)
        try:
            if args.action == "validate":
                if args.expected_cluster_uid is not None:
                    raise ValueError("An expected cluster UID is only valid for bootstrap")
                version = self.validate_configuration()
                _report(f"Validated official Argo CD {version} bootstrap.")
            elif args.execute:
                self.execute(
                    args.action,
                    state_root=args.state_root,
                    expected_cluster_uid=args.expected_cluster_uid,
                )
            else:
                state_root = local_kind.normalize_state_root(args.state_root)
                for command in self.commands(
                    args.action,
                    state_root=state_root,
                    expected_cluster_uid=args.expected_cluster_uid,
                ):
                    _report(json.dumps(command))
                _report("Preview only. Add --execute to operate Argo CD on the selected substrate.")
        except (OSError, ValueError, TypeError, yaml.YAMLError) as error:
            _report(f"Local Argo CD bootstrap error: {error}")
            return 1
        return 0
