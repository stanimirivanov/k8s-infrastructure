"""Explicit delegated Argo preview/apply/health/handoff/removal for I01 consumers."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import URLError

import yaml

from ..cli import CheckoutParser  # noqa: TID252  Use the selected checkout.
from ..isolated import Target, compat  # noqa: TID252  Use the selected archive.
from ._delegation import Delegation, load_delegation
from ._operations import Authority

type Document = dict[str, Any]


def _emit(message: str) -> None:
    sys.stdout.write(message + "\n")


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = CheckoutParser(description=__doc__)
    parser.add_argument(
        "action", choices=("asset-check", "apply", "health", "handoff", "remove", "qualify")
    )
    parser.add_argument("--profile", choices=compat.PROFILES)
    parser.add_argument("--consumer")
    parser.add_argument("--docker-context")
    parser.add_argument("--state-root", type=Path)
    parser.add_argument("--https-port", type=int)
    parser.add_argument("--delegation", type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_confirmation("--confirm-remove", "remove")
    return parser.parse_args(argv)


@dataclass(frozen=True)
class Command:
    """Bind the explicit qualify action independently of provider operations."""

    authority: Authority
    qualify: Callable[[Target, Delegation], Document]

    def main(self, argv: list[str] | None = None) -> int:
        """Dispatch the compatibility command with bounded public diagnostics."""
        args = _arguments(argv)
        try:
            if args.action == "asset-check":
                self._assets()
            else:
                _emit(json.dumps(self._dispatch(args), indent=2))
            return 0
        except ValueError as error:
            # JSON/YAML parsing can quote arbitrary input; never echo those details.
            if isinstance(error, json.JSONDecodeError):
                _emit(
                    "Delegated Argo input or response could not be parsed; private details withheld."
                )
            else:
                _emit(f"Delegated Argo refused or incomplete: {error}")
        except (OSError, URLError, TypeError, KeyError, yaml.YAMLError):
            _emit(
                "Delegated Argo prerequisite, input or command failed; partial state retained and private details withheld."
            )
        return 1

    def _assets(self) -> None:
        delegation = Delegation("validation", ("validation-apps",), ("reviewed-template",))
        assets = self.authority.assets.download_assets()
        self.authority.renderer.render(delegation, assets)
        self.authority.renderer.render(delegation, assets, networking=True, minimal=True)
        _emit("Delegated Argo assets verified by SHA-256; no cluster access.")

    def _dispatch(self, args: argparse.Namespace) -> Document:
        if any(
            value is None
            for value in (
                args.profile,
                args.consumer,
                args.docker_context,
                args.state_root,
                args.delegation,
            )
        ):
            raise ValueError(
                "Explicit profile, consumer, Docker context, state root and delegation required"
            )
        target = Target(
            args.consumer, args.docker_context, args.state_root, args.profile, args.https_port
        )
        delegation = load_delegation(args.delegation, target)
        if not args.execute:
            return {
                "action": args.action,
                "execution": "not-performed",
                "cluster": target.name,
                "context": target.context,
                "dockerContext": target.docker_context,
                "delegationDigest": delegation.digest,
                "gitopsNamespace": delegation.gitops,
                "controllerNamespace": delegation.controllers,
                "managedNamespace": delegation.managed,
                "requiredConsumerOwnedNamespaces": [
                    *delegation.workload_namespaces,
                    delegation.managed,
                ],
                "approvedTemplates": delegation.approved_templates,
                "assets": self.authority.assets.selection(),
                "mutations": "Provider-owned controller resources, shared APIs when absent, delegated roles and native admission; no consumer Namespace/Project/Application/template/credential installation. Qualify explicitly creates a neutral test template/workflow and restarts only this controller. Removal retains shared APIs, namespaces, Secrets and consumer records.",
            }

        if args.action == "apply":
            return self.authority.apply(target, delegation)
        if args.action == "remove":
            return self.authority.remove(target, delegation, args.confirm_remove)
        if args.action == "qualify":
            return self.qualify(target, delegation)
        return self.authority.health(target, delegation)
