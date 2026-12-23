"""Operate the reviewed local-kind substrate profile."""

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .. import LocalKind  # noqa: TID252  Use the selected archive's own provider.
from ..cli import CheckoutParser  # noqa: TID252  Use the selected checkout.
from ._policy import check_nodes, kubeconfig, load_profile, normalize_state_root


def _report(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


@dataclass(frozen=True)
class _Selection:
    """Read the reviewed Perfeng profile independently of the runner."""

    provider: Path
    name: str
    image: str

    def __post_init__(self) -> None:
        """Only the Perfeng identity owns this dedicated kubeconfig."""
        if self.name != "perfeng-local":
            raise ValueError("Local kind profile differs from the reviewed compatibility identity")

    @property
    def profile(self) -> Path:
        """Locate the reviewed manifest independently of the caller's working directory."""
        return self.provider / "clusters/local-kind/perfeng-local/cluster-config.yaml"

    def load_profile(self, path: Path | None = None) -> dict[str, Any]:
        """Validate the selected manifest against the pin."""
        return load_profile(path or self.profile, self.name, self.image)


def validate_configuration(root: Path, name: str, image: str) -> None:
    """Check the Perfeng identity and pinned topology without a command runner."""
    _Selection(root, name, image).load_profile()


@dataclass(frozen=True)
class Lifecycle(_Selection):
    """Bind the archive identity and command adapter separately from consumer state."""

    run: Callable[[list[str]], str]

    def verify_local_docker(self) -> None:
        """Check the selected Docker endpoint without discovering clusters."""
        LocalKind(self.run).verify_local_docker()

    def commands(self, action: str, root: Path | None = None) -> list[list[str]]:
        """Build the reviewed command arrays for the selected state root."""
        config = str(kubeconfig(root or self.provider))
        kubectl = ["kubectl", "--kubeconfig", config, "--context", f"kind-{self.name}"]
        if action == "up":
            self.load_profile()
            return [
                [
                    "kind",
                    "create",
                    "cluster",
                    "--name",
                    self.name,
                    "--config",
                    str(self.profile),
                    "--kubeconfig",
                    config,
                    "--wait",
                    "300s",
                    "--retain",
                ],
                [*kubectl, "wait", "--for=condition=Ready", "nodes", "--all", "--timeout=300s"],
            ]
        if action == "health":
            return [
                [*kubectl, "get", "nodes", "-o", "json"],
                [
                    *kubectl,
                    "-n",
                    "kube-system",
                    "rollout",
                    "status",
                    "deployment/coredns",
                    "--timeout=60s",
                ],
            ]
        if action == "down":
            return [["kind", "delete", "cluster", "--name", self.name, "--kubeconfig", config]]
        raise ValueError("Unknown action")

    def verify_context(self, root: Path) -> None:
        """Require the dedicated kubeconfig to match the named cluster."""
        config = kubeconfig(root)
        expected = yaml.safe_load(self.run(["kind", "get", "kubeconfig", "--name", self.name]))
        actual = yaml.safe_load(config.read_text(encoding="utf-8"))
        if not isinstance(expected, dict) or not expected.get("clusters") or actual != expected:
            raise ValueError(
                "Local kubeconfig does not match the named kind cluster; refusing access"
            )

    def execute(
        self, action: str, root: Path | None = None, confirmation: str | None = None
    ) -> None:
        """Execute a single guarded operation, retaining failed creation evidence."""
        if action not in {"up", "health", "down"}:
            raise ValueError("Unknown executable local-kind action")
        root = normalize_state_root(root or self.provider)
        if action == "down" and confirmation != self.name:
            raise ValueError(
                "Deletion requires --confirm-delete perfeng-local; all cluster data is lost"
            )
        commands = self.commands(action, root)
        present = self._present()
        config = kubeconfig(root)
        if action == "up":
            if present or config.exists():
                raise ValueError(
                    "Cluster or kubeconfig already exists; startup never deletes or adopts it"
                )
            self._create(root, config, *commands)
            return
        if not present:
            raise ValueError("Named local cluster does not exist")
        _report("Checking cluster credentials...")
        self.verify_context(root)
        if action == "health":
            nodes, dns = commands
            _report("[1/2] Checking node readiness and placement...")
            check_nodes(json.loads(self.run(nodes)))
            _report("[2/2] Checking CoreDNS rollout...")
            self.run(dns)
            return
        _report("[1/1] Deleting the confirmed local cluster...")
        self.run(commands[0])
        config.unlink(missing_ok=True)
        _report(
            "Deleted perfeng-local and its dedicated kubeconfig. Cluster-local data is not recoverable."
        )

    def _present(self) -> bool:
        _report("Checking kind version...")
        version = self.run(["kind", "version"]).split()
        if len(version) < 2 or version[1] != "v0.31.0":
            raise ValueError("This local layout requires kind v0.31.0")
        _report("Discovering local clusters...")
        return self.name in LocalKind(self.run).clusters()

    def _create(self, root: Path, config: Path, create: list[str], wait: list[str]) -> None:
        _report("Checking kubectl and the local Docker engine...")
        LocalKind(self.run).check_creation_tools()
        config.parent.mkdir(mode=0o700, exist_ok=True)
        config.touch(mode=0o600, exist_ok=False)
        _report("[1/2] Creating kind cluster (initial image download may take several minutes)...")
        self.run(create)
        _report("[2/2] Waiting for nodes to become Ready...")
        self.verify_context(root)
        self.run(wait)

    def ensure(self, root: Path | None = None) -> None:
        """Create only an absent pair, then verify both new and reused targets."""
        root = normalize_state_root(root or self.provider)
        _report("Discovering the named local cluster...")
        LocalKind(self.run).ensure(
            self.name, kubeconfig(root), lambda action: self.execute(action, root)
        )

    def main(self, argv: list[str] | None = None, *, actions: tuple[str, ...]) -> int:
        """Preview or execute the requested lifecycle action."""
        parser = CheckoutParser(description=__doc__)
        parser.add_argument("action", choices=actions)
        parser.add_argument("--execute", action="store_true")
        parser.add_confirmation("--confirm-delete", "down")
        parser.add_argument("--state-root", type=Path, default=self.provider)
        args = parser.parse_args(argv)
        try:
            self.load_profile()
            state_root = normalize_state_root(args.state_root)
            if args.execute:
                if args.action == "ensure":
                    self.ensure(state_root)
                else:
                    self.execute(args.action, state_root, args.confirm_delete)
                if args.action != "down":
                    _report(f"Local cluster action completed: {args.action}")
            else:
                if args.action == "ensure":
                    _report(json.dumps(["kind", "get", "clusters"]))
                    _report("Execution creates the cluster if absent and always checks its health.")
                else:
                    for command in self.commands(args.action, state_root):
                        _report(json.dumps(command))
                _report("Preview only. Add --execute to operate the selected local substrate.")
        except (OSError, ValueError, yaml.YAMLError) as error:
            _report(f"Local kind lifecycle error: {error}")
            return 1
        return 0
