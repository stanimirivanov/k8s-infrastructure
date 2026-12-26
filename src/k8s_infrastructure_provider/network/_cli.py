"""Networking previews, explicit partial bootstrap recovery and native qualification."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import URLError

import yaml

from ..isolated import Target, parse_target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as profiles  # noqa: TID252  Use the selected archive.
from ..runtime import Failure  # noqa: TID252  Use the selected archive.
from . import _resources as resources
from ._operations import Network

type Document = dict[str, Any]


MINIMAL_PROFILE = profiles.MINIMAL_PROFILE
NETWORK_PROFILES = profiles.NETWORK_PROFILES
_QUALIFICATION_EGRESS = (
    "Exercise traffic and TLS, including outbound HTTPS probes from the neutral client "
    "to raw.githubusercontent.com and registry-1.docker.io."
)


def _emit(message: str) -> None:
    sys.stdout.write(message + "\n")


@dataclass(frozen=True)
class Command:
    """Route explicit operations and preview without acquiring live credentials."""

    network: Network
    validate_hostname: Callable[[str], str]
    workloads: Callable[[Target], list[Document]]
    verify_rendered_images: Callable[[str, dict[str, list[str]]], None]
    qualify: Callable[[Target, str], Document]
    qualify_minimal: Callable[[Target, str, Document, str], Document]

    def main(self, argv: list[str] | None = None) -> int:
        """Dispatch the original preview and explicit execution routes."""
        args = parse_target("network", __doc__, argv)
        try:
            if args.action == "asset-check":
                self._assets()
            else:
                _emit(json.dumps(self._dispatch(args), indent=2))
            return 0
        except Failure as error:
            _emit(
                json.dumps(
                    {
                        "failure": error.evidence,
                        "receipt": "Check the selected target's private network qualification receipt if reserved.",
                    }
                )
            )
        except ValueError as error:
            _emit(
                "Networking input/response parsing failed; private details withheld."
                if isinstance(error, json.JSONDecodeError)
                else f"Networking refused or incomplete: {error}"
            )
        except (OSError, URLError, TypeError, KeyError, yaml.YAMLError):
            _emit(
                "Networking prerequisite or command failed; partial state retained; private details withheld."
            )
        return 1

    def _assets(self) -> None:
        assets = self.network.assets.download()
        with tempfile.TemporaryDirectory(prefix="network-assets-") as directory:
            for profile in (*NETWORK_PROFILES, MINIMAL_PROFILE):
                target = Target("qual-validation", "local-engine", Path(directory), profile, 18443)
                shared, documents, bounds = self.network.assets.render_accounted(target, *assets)
                if profile == MINIMAL_PROFILE:
                    minimal_images = resources.required_images(
                        resources.controllers(documents), self.workloads(target)
                    )
                    self.verify_rendered_images("network", minimal_images)
                    _emit(
                        json.dumps(
                            {
                                "minimalDemoRequiredImages": minimal_images,
                                "minimalDemoResourceEnvelope": bounds,
                            },
                            sort_keys=True,
                        )
                    )
                _emit(
                    f"Verified pinned networking assets and Helm render for {profile}: "
                    f"{len(shared)} APIs, {len(documents)} resources; no cluster access."
                )

    def _dispatch(self, args: argparse.Namespace) -> Document:
        if any(
            value is None
            for value in (
                args.profile,
                args.consumer,
                args.docker_context,
                args.state_root,
                args.https_port,
            )
        ):
            raise ValueError(
                "Explicit profile, consumer, Docker context, private state root and HTTPS port required"
            )
        target = Target(
            args.consumer, args.docker_context, args.state_root, args.profile, args.https_port
        )
        target.check_state()
        hostname = self.validate_hostname(args.hostname or f"{target.consumer}.localhost")
        if target.profile == MINIMAL_PROFILE:
            if args.action != "qualify" or not target.consumer.startswith("qual-"):
                raise ValueError(
                    "Minimal-demo only supports dedicated cold networking qualification on a qual- target"
                )
            if args.execute:
                if args.request is None or not args.host_id:
                    raise ValueError(
                        "Minimal-demo requires the original admission request and current host ID"
                    )
                return self.qualify_minimal(
                    target, hostname, json.loads(profiles.read_bounded(args.request)), args.host_id
                )
        elif args.request is not None or args.host_id is not None:
            raise ValueError("Host admission inputs are only supported for minimal-demo")
        if not args.execute:
            return self._preview(args, target, hostname)
        return self._execute(args, target, hostname)

    def _execute(self, args: argparse.Namespace, target: Target, hostname: str) -> Document:
        if args.action == "apply":
            result = self.network.resume(target)
        elif args.action in {"health", "handoff"}:
            result = self.network.health(target)
        elif args.action == "qualify":
            result = self.qualify(target, hostname)
        else:
            self.network.lifecycle.down(target, args.confirm_delete)
            result = {
                "cluster": target.name,
                "outcome": "removed",
                "hostTrustStoreChanged": False,
            }
        return result

    def _preview(self, args: argparse.Namespace, target: Target, hostname: str) -> Document:
        release_reads = (
            "read verified staged release inputs when selected, otherwise download 24 pinned networking assets over host-side HTTPS"
            if target.profile == "isolated-network-local"
            else "download 24 pinned networking assets over host-side HTTPS"
        )
        health = (
            f"Verify private owner and live identity; {release_reads}, then read "
            "controller readiness and GatewayClass; no desired-state mutation."
        )
        effects = {
            "apply": f"Verify the exact partial creation and owner; {release_reads}, install Cilium and Gateway API schemas, namespaces, controllers, GatewayClass and admission resources; record ready ownership after checks.",
            "health": health,
            "handoff": health,
            "qualify": (
                f"Check healthy ownership; {release_reads} and create neutral "
                "namespaces, probe workloads, policies, TLS Secret, Gateway and routes. "
                f"{_QUALIFICATION_EGRESS} Fixtures retained for inspection."
            ),
            "remove": "Verify exact ownership, delete the whole target including node-local data and clear its dedicated state after confirmed absence. Host trust store stays intact.",
        }
        return {
            "action": args.action,
            "execution": "not-performed",
            "cluster": target.name,
            "context": target.context,
            "dockerContext": target.docker_context,
            "profile": target.profile,
            "kubeconfigReference": str(target.path("kubeconfig")),
            "origin": f"https://{hostname}:{target.https_port}",
            "mutations": (
                "Verify admitted capped pre-Cilium nodes; required host-side HTTPS downloads of the pinned "
                "Cilium chart and Gateway API/Cilium CRD manifests (24 assets). Verify separately pre-staged images "
                "on the assigned nodes; install Cilium and Gateway API resources "
                "and create disposable bounded probe fixtures including policy and TLS. "
                f"{_QUALIFICATION_EGRESS} Retain receipt and fixtures; remove through minimal_bootstrap down."
                if target.profile == MINIMAL_PROFILE
                else effects[args.action]
            ),
            "approval": (
                f"Separate deletion approval required; --execute --confirm-delete {target.name}"
                if args.action == "remove"
                else "Explicit qualification approval required; --execute, original --request and --host-id"
                if target.profile == MINIMAL_PROFILE
                else "Explicit approval required for this action and target; --execute"
            ),
            "kindConfiguration": self.network.lifecycle.profiles.configuration(target),
            "assets": self.network.assets.selection(),
        }
