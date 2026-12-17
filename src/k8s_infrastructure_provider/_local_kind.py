"""Guard local kind discovery, creation and health verification."""

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class LocalKind:
    """Use a bounded runner that inherits the selected Docker environment."""

    run: Callable[[list[str]], str]

    def verify_local_docker(self) -> None:
        """Refuse remote overrides and contexts before contacting the engine."""
        override = os.environ.get("DOCKER_HOST")
        if override and not override.startswith(("unix://", "npipe://")):
            raise ValueError("Remote/TCP Docker endpoints are not allowed by local cluster tooling")
        endpoint = json.loads(
            self.run(
                ["docker", "context", "inspect", "--format", "{{json .Endpoints.docker.Host}}"]
            )
        )
        if not isinstance(endpoint, str) or not endpoint.startswith(("unix://", "npipe://")):
            raise ValueError("Select a local Docker socket context before continuing")

    def clusters(self) -> list[str]:
        """Recheck the current selection on every inventory, including after ensure."""
        self.verify_local_docker()
        return self.run(["kind", "get", "clusters"]).splitlines()

    def check_creation_tools(self) -> None:
        """Check the local client and engine before reserving cluster state."""
        try:
            self.run(["kubectl", "version", "--client"])
        except FileNotFoundError:
            raise ValueError(
                "Install kubectl and ensure it is on PATH before creating a cluster"
            ) from None
        except (OSError, ValueError):
            raise ValueError(
                "Check that 'kubectl version --client' works before creating a cluster"
            ) from None
        self.run(["docker", "info"])

    def ensure(
        self, name: str, config: Path, execute: Callable[[Literal["up", "health"]], None]
    ) -> None:
        """Create only an absent pair and require health on both paths."""
        present = name in self.clusters()
        if present and not config.exists():
            raise ValueError("Named local cluster exists without its dedicated kubeconfig")
        if not present:
            if config.exists():
                raise ValueError("Dedicated kubeconfig exists without the named local cluster")
            execute("up")
        execute("health")
