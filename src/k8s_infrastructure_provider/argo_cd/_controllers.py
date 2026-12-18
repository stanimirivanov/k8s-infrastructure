"""Use native rollout status and bounded failure summaries for the reviewed controllers."""

import json
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from ..rollout import workload_summary  # noqa: TID252  Use the selected archive formatter.


def _report(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


@dataclass(frozen=True)
class Controllers:
    """Use one controller selection and native command for preview and execution."""

    run: Callable[[list[str]], str]
    ROLLOUT_TIMEOUT = 300
    DEPLOYMENTS = (
        "argocd-applicationset-controller",
        "argocd-dex-server",
        "argocd-notifications-controller",
        "argocd-redis",
        "argocd-repo-server",
        "argocd-server",
    )
    STATEFULSETS = ("argocd-application-controller",)

    @classmethod
    def targets(cls) -> Iterator[tuple[str, str]]:
        """Yield each non-HA controller once in rollout order."""
        for name in cls.DEPLOYMENTS:
            yield "deployment", name
        for name in cls.STATEFULSETS:
            yield "statefulset", name

    @classmethod
    def _command(cls, kube: list[str], kind: str, name: str) -> list[str]:
        return [*kube, "rollout", "status", f"{kind}/{name}", f"--timeout={cls.ROLLOUT_TIMEOUT}s"]

    @classmethod
    def rollout_commands(cls, kube: list[str]) -> list[list[str]]:
        """Build the same bounded command vectors used by the live waits."""
        return [cls._command(kube, kind, name) for kind, name in cls.targets()]

    @classmethod
    def _require_controller(cls, kind: str, name: str) -> None:
        if (kind, name) not in cls.targets():
            raise ValueError("Expected a reviewed Argo CD controller")

    def diagnostic_json(self, command: list[str]) -> dict[str, Any] | None:
        """Read one diagnostic object without replacing the original failure."""
        try:
            output = self.run(command)
            if not output.strip():
                return None
            value = json.loads(output)
            return value if isinstance(value, dict) else None
        except (OSError, ValueError, TypeError, RecursionError):
            return None

    def workload_diagnostics(self, kube: list[str], kind: str, name: str) -> list[str]:
        """Read concise status for one controller and its Pods."""
        self._require_controller(kind, name)
        workload = self.diagnostic_json([*kube, "get", kind, name, "-o", "json"])
        pods = self.diagnostic_json(
            [*kube, "get", "pods", "-l", f"app.kubernetes.io/name={name}", "-o", "json"]
        )
        return workload_summary(kind, name, workload, pods)

    def wait_for_workload(self, kube: list[str], kind: str, name: str) -> None:
        """Wait for one controller and diagnose a bounded rollout failure."""
        self._require_controller(kind, name)
        target = f"Argo CD {kind} {name}"
        _report(f"Waiting for {target} rollout ({self.ROLLOUT_TIMEOUT}s)...")
        try:
            self.run(self._command(kube, kind, name))
        except (OSError, ValueError) as error:
            for line in self.workload_diagnostics(kube, kind, name):
                _report(line)
            raise ValueError(
                f"{target} did not complete its rollout within {self.ROLLOUT_TIMEOUT}s"
            ) from error

    def wait_for_argocd(self, kube: list[str]) -> None:
        """Wait for every controller in the reviewed non-HA installation."""
        for kind, name in self.targets():
            self.wait_for_workload(kube, kind, name)
