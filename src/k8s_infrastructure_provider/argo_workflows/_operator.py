"""Install the verified, namespace-scoped Argo Workflows substrate."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import yaml

from .. import assets  # noqa: TID252  Use the selected provider's shared transport.
from ..cli import CheckoutParser  # noqa: TID252  Use the selected checkout.
from ._namespace import ADDON, NAMESPACE, declared, namespace_command, validate_live_namespace
from ._plan import Plan, plan


class _Kind(Protocol):
    @property
    def CONTEXT(self) -> str: ...
    def normalize_state_root(self, root: Path) -> Path: ...
    def kubeconfig(self, root: Path) -> Path: ...
    def execute(self, action: str, root: Path) -> None: ...
    def run(self, command: list[str], *, input_data: bytes | None = None) -> str: ...


def load_selection(root: Path) -> dict[str, str]:
    """Validate the selected checkout release without a live operator."""
    path = root / ADDON / "release.json"
    return assets.validate_selection(json.loads(path.read_text(encoding="utf-8")))


def _report(message: str) -> None:
    sys.stdout.write(message + "\n")


@dataclass(frozen=True)
class Workflows:
    """Bind the selected checkout to the kind health check and bounded runner."""

    provider: Path
    kind: _Kind
    addon = ADDON
    namespace = NAMESPACE
    namespace_command = staticmethod(namespace_command)
    validate_live_namespace = staticmethod(validate_live_namespace)

    def __post_init__(self) -> None:
        """Refuse an unrelated context before preparing any command."""
        if self.kind.CONTEXT != "kind-perfeng-local":
            raise ValueError("Invalid Argo Workflows context")

    def load_selection(self, root: Path | None = None) -> dict[str, str]:
        """Validate the release declaration offline."""
        return load_selection(root or self.provider)

    def validate_namespace(self, root: Path | None = None) -> dict[str, Any]:
        """Validate the local namespace against its selected release."""
        return declared(root or self.provider, self.load_selection(root)["version"])

    def kubectl(self, state_root: Path) -> list[str]:
        """Bind kubectl to the selected kind target and Workflows namespace."""
        return [
            "kubectl",
            "--kubeconfig",
            str(self.kind.kubeconfig(state_root)),
            "--context",
            self.kind.CONTEXT,
            "--namespace",
            NAMESPACE,
            "--request-timeout=30s",
        ]

    def commands(
        self, action: str, root: Path | None = None, state_root: Path | None = None
    ) -> list[list[str]]:
        """Build a checked offline preview for historical callers."""
        self.validate_namespace(root)
        return self._plan(action, root or self.provider, state_root or self.provider).commands()

    def _plan(self, action: str, root: Path, state_root: Path) -> Plan:
        return plan(action, root, self.kubectl(state_root), assets.workflow_crd_names())

    def execute(
        self, action: str, root: Path | None = None, state_root: Path | None = None
    ) -> None:
        """Check target and namespace ownership before installation or health."""
        state_root = self.kind.normalize_state_root(state_root or self.provider)
        root = root or self.provider
        selection = self.load_selection(root)
        expected = declared(root, selection["version"])
        steps = self._plan(action, root, state_root)
        self.kind.execute("health", state_root)
        current = self.kind.run(steps.lookup)
        validate_live_namespace(current, expected, allow_missing=action == "bootstrap")
        if install := steps.install:
            if not current.strip() and (
                self.kind.run(install.crds).strip() or self.kind.run(install.priority).strip()
            ):
                raise ValueError(
                    "Workflow CRDs or priority class already exist without an owned namespace"
                )
            data = assets.download_manifest(selection)
            self.kind.run(install.namespace)
            validate_live_namespace(self.kind.run(steps.lookup), expected, allow_missing=False)
            self.kind.run(install.manifest, input_data=data)
            validate_live_namespace(self.kind.run(steps.lookup), expected, allow_missing=False)
        for command in steps.rollouts:
            self.kind.run(command)
        _report(f"Local Argo Workflows action completed: {action}")

    def main(self, argv: list[str] | None = None) -> int:
        """Validate, verify the upstream asset, preview or explicitly execute."""
        parser = CheckoutParser(description=__doc__)
        parser.add_argument("action", choices=("validate", "asset-check", "bootstrap", "health"))
        parser.add_argument("--execute", action="store_true")
        parser.add_argument("--state-root", type=Path, default=self.provider)
        args = parser.parse_args(argv)
        try:
            if args.execute and args.action in {"bootstrap", "health"}:
                self.execute(args.action, state_root=args.state_root)
                return 0
            selection = self.load_selection()
            version = selection["version"]
            declared(self.provider, version)
            if args.action == "validate":
                _report(f"Validated Argo Workflows {version} selection and namespace.")
            elif args.action == "asset-check":
                assets.download_manifest(selection)
                _report(f"Verified Argo Workflows {version} asset, topology and SHA-256.")
            else:
                state_root = self.kind.normalize_state_root(args.state_root)
                for command in self._plan(args.action, self.provider, state_root).commands():
                    _report(json.dumps(command))
                _report(f"Manifest: {selection['url']} (SHA-256 {selection['sha256']})")
                _report("Preview only. Add --execute to contact the selected kind cluster.")
        except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as error:
            _report(f"Local Argo Workflows error: {error}")
            return 1
        return 0
