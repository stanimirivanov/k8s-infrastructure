"""Preview and operate local database capabilities."""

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

from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as profiles  # noqa: TID252  Use the selected archive.
from ..runtime import Failure  # noqa: TID252  Use the selected archive.
from ._assets import CONTROLLERS
from ._operations import Groups
from ._policy import Policy

type Document = dict[str, Any]


NETWORK_PROFILES = profiles.NETWORK_PROFILES
MINIMAL_PROFILE = profiles.MINIMAL_PROFILE


def _emit(message: str) -> None:
    sys.stdout.write(message + "\n")


_DESCRIPTION = "Preview, install, observe and explicitly qualify local database capabilities."


@dataclass(frozen=True)
class Command:
    """Dispatch offline review, provider operations and explicit disposable checks."""

    policy: Policy
    namespaces: Callable[[Path, Target], tuple[str, ...]]
    qualify: Callable[[Target], Document]
    qualify_minimal: Callable[[Target, Document, str], Document]
    required_images: Callable[[Groups], dict[str, list[str]]]
    verify_images: Callable[[str, dict[str, list[str]]], None]
    bounds: Callable[[Target, Groups], Document]

    def main(self, argv: list[str] | None = None) -> int:
        """Run the database CLI and return its command exit status."""
        parser = argparse.ArgumentParser(description=_DESCRIPTION)
        parser.add_argument(
            "action", choices=("asset-check", "apply", "health", "handoff", "qualify")
        )
        parser.add_argument("--consumer")
        parser.add_argument("--profile", choices=(*NETWORK_PROFILES, MINIMAL_PROFILE))
        parser.add_argument("--docker-context")
        parser.add_argument("--state-root", type=Path)
        parser.add_argument("--https-port", type=int)
        parser.add_argument("--delegation", type=Path)
        parser.add_argument("--request", type=Path)
        parser.add_argument("--host-id")
        parser.add_argument("--execute", action="store_true")
        args = parser.parse_args(argv)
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
                        "receipt": "Check the selected target's private database qualification receipt if reserved.",
                    }
                )
            )
        except ValueError as error:
            _emit(
                "Database response parsing failed; private details withheld."
                if isinstance(error, json.JSONDecodeError)
                else f"Database capability refused or incomplete: {error}"
            )
        except (OSError, URLError, TypeError, KeyError, yaml.YAMLError):
            _emit(
                "Database prerequisite or command failed; partial state retained; private details withheld."
            )
        return 1

    def _assets(self) -> None:
        provider = self.policy.database.assets
        assets = provider.download()
        with tempfile.TemporaryDirectory(prefix="database-assets-") as directory:
            target = Target(
                "validation", "local-engine", Path(directory), "isolated-network-local", 18444
            )
            groups = provider.render(target, assets)
            minimal = Target(
                "qual-validation", "local-engine", Path(directory), MINIMAL_PROFILE, 18444
            )
            minimal_groups = provider.render(minimal, assets)
            minimal_images = self.required_images(minimal_groups)
            self.verify_images("database", minimal_images)
            _emit(
                json.dumps(
                    {
                        "minimalDemoRequiredImages": minimal_images,
                        "minimalDemoResourceEnvelope": self.bounds(minimal, minimal_groups),
                    },
                    sort_keys=True,
                )
            )
        _emit(
            f"Verified database assets and {sum(len(docs) for docs in groups.values())} resources; no cluster access."
        )

    def _dispatch(self, args: argparse.Namespace) -> Document:
        if any(
            value is None
            for value in (
                args.consumer,
                args.profile,
                args.docker_context,
                args.state_root,
                args.https_port,
            )
        ):
            raise ValueError(
                "Explicit consumer, network profile, Docker context, private state and HTTPS port required"
            )
        target = Target(
            args.consumer, args.docker_context, args.state_root, args.profile, args.https_port
        )
        target.check_state()
        if target.profile == MINIMAL_PROFILE:
            return self._minimal(target, args)
        if args.request is not None or args.host_id is not None:
            raise ValueError("Host admission inputs are only supported for minimal-demo")
        spaces = self.namespaces(args.delegation, target) if args.delegation else ()
        if args.delegation and not spaces:
            raise ValueError("Database delegation requires explicit databaseNamespaces opt-in")
        if not args.execute:
            return {
                **self._preview(target, args),
                "databaseNamespaces": spaces,
                "controllers": list(CONTROLLERS),
                "controllerRequests": {"cpu": "300m", "memory": "448Mi"},
                "qualification": "One neutral namespace, one single-instance PostgreSQL Cluster and one mount probe; two 1Gi claims. Restart its database Pod, delete/recreate only its CNPG operator Deployment, delete neutral owner/PVC and explicitly rebind the exact retained PV. No consumer backup or bucket created.",
                "disposal": "Whole-target removal destroys node-local data; requires separate exact confirmation and authorization.",
            }
        return self._execute(target, args.action, spaces)

    def _minimal(self, target: Target, args: argparse.Namespace) -> Document:
        if args.action != "qualify" or not target.consumer.startswith("qual-") or args.delegation:
            raise ValueError(
                "Minimal-demo supports only disposable database controller qualification"
            )
        if args.execute:
            if args.request is None or not args.host_id:
                raise ValueError(
                    "Minimal-demo requires the original admission request and current host ID"
                )
            return self.qualify_minimal(
                target, json.loads(profiles.read_bounded(args.request)), args.host_id
            )
        return {
            **self._preview(target, args),
            "controllerPlacement": "worker",
            "controllers": list(CONTROLLERS),
            "qualification": "Continue the exact successful minimal-demo network qualification. Stage five bounded controllers, verify webhook and certificate issuance, then verify individual stop-before-start replacements. No persisted database instance or PVC.",
        }

    def _preview(self, target: Target, args: argparse.Namespace) -> Document:
        assets = self.policy.database.assets
        release = assets.selection()
        return {
            "action": args.action,
            "execution": "not-performed",
            "cluster": target.name,
            "context": target.context,
            "dockerContext": target.docker_context,
            "assets": release,
            "storageClass": assets.storage_class(target, release=release),
        }

    def _execute(self, target: Target, action: str, spaces: tuple[str, ...]) -> Document:
        if action == "qualify":
            if spaces:
                raise ValueError(
                    "Neutral qualification must not select consumer database namespaces"
                )
            return self.qualify(target)
        database = self.policy.database
        if action == "apply":
            result = database.install(target)
            if spaces:
                result.update(self.policy.configure(target, spaces))
        else:
            result = database.health(target)
            if spaces:
                result.update(self.policy.health(target, spaces))
        return result
