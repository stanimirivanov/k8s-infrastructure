"""Build the same target-bound commands for preview and execution."""

from dataclasses import dataclass
from pathlib import Path

from ._namespace import ADDON, namespace_command


@dataclass(frozen=True)
class Install:
    """Group first-install ownership checks and the two server-side applies."""

    crds: list[str]
    priority: list[str]
    namespace: list[str]
    manifest: list[str]


@dataclass(frozen=True)
class Plan:
    """Keep apply commands out of a read-only health plan."""

    lookup: list[str]
    install: Install | None
    rollouts: list[list[str]]

    def commands(self) -> list[list[str]]:
        """Preserve the historical offline command list."""
        steps = [self.lookup]
        if self.install:
            steps.extend(
                [
                    self.install.crds,
                    self.install.priority,
                    self.install.namespace,
                    self.install.manifest,
                    self.lookup,
                ]
            )
        return [*steps, *self.rollouts]


def plan(action: str, root: Path, kube: list[str], crds: tuple[str, ...]) -> Plan:
    """Scope bootstrap and health to the two pinned controllers."""
    if action not in {"bootstrap", "health"}:
        raise ValueError("Unknown Argo Workflows action")
    install = None
    if action == "bootstrap":
        optional = ["--ignore-not-found", "-o", "name"]
        apply = [*kube, "apply", "--server-side", "-f"]
        install = Install(
            [*kube, "get", "crd", *crds, *optional],
            [*kube, "get", "priorityclass", "workflow-controller", *optional],
            [*apply, str(root / ADDON / "namespace.yaml")],
            [*apply, "-"],
        )
    return Plan(
        namespace_command(kube),
        install,
        [
            [*kube, "rollout", "status", f"deployment/{name}", "--timeout=300s"]
            for name in ("workflow-controller", "argo-server")
        ],
    )
