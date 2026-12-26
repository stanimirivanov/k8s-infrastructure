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

from ..isolated import Target, parse_target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as profiles  # noqa: TID252  Use the selected archive.
from ..runtime import Failure  # noqa: TID252  Use the selected archive.
from ._assets import CONTROLLERS
from ._operations import Groups
from ._policy import Policy

type Document = dict[str, Any]


MINIMAL_PROFILE = profiles.MINIMAL_PROFILE


def _emit(message: str) -> None:
    sys.stdout.write(message + "\n")


_DESCRIPTION = "Preview, install, observe and explicitly qualify local database capabilities."

_ADMISSION_WRITES = (
    "One ResourceQuota per selected namespace, two cluster-scoped ValidatingAdmissionPolicy "
    "objects and two cluster-scoped ValidatingAdmissionPolicyBinding objects; the policies match only those namespaces."
)
_OPERATOR_REFETCH = (
    "Operator recovery re-fetches the three pinned cert-manager, CloudNativePG and Barman "
    "HTTPS manifests even with staged release inputs."
)
_MINIMAL_INPUTS = (
    "Required host-side HTTPS downloads: three pinned database manifests and 24 networking assets "
    "to revalidate the retained network. Read the local kind storage reference and verify separately pre-staged images on the original worker."
)
_MINIMAL_RECOVERY_WRITES = (
    "Create a recovery Certificate and an inert cluster-scoped ValidatingWebhookConfiguration "
    "with an empty rule list to verify public CA injection."
)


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
        args = parse_target("database", _DESCRIPTION, argv)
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
        if args.action == "qualify" and spaces:
            raise ValueError("Neutral qualification must not select consumer database namespaces")
        if not args.execute:
            return {
                **self._preview(target, args, spaces),
                "databaseNamespaces": spaces,
                "controllers": list(CONTROLLERS),
                "controllerRequests": {"cpu": "300m", "memory": "448Mi"},
                "qualification": (
                    f"Separate qualify action: neutral namespace {target.consumer}-database-qual with its own admission policy. "
                    f"{_ADMISSION_WRITES} One single-instance PostgreSQL Cluster and one mount probe; "
                    "two 1Gi claims. Restart its database Pod, delete/recreate only its CNPG operator "
                    "Deployment, delete neutral owner/PVC and explicitly rebind the exact retained PV. "
                    f"{_OPERATOR_REFETCH} No consumer backup or bucket created."
                ),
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
            "qualification": (
                f"Continue the exact successful minimal-demo network qualification. {_MINIMAL_INPUTS} "
                "Install five bounded controllers, verify webhook and certificate issuance, then verify "
                f"individual stop-before-start replacements. {_MINIMAL_RECOVERY_WRITES} No persisted database instance or PVC."
            ),
        }

    def _preview(
        self, target: Target, args: argparse.Namespace, spaces: tuple[str, ...] = ()
    ) -> Document:
        assets = self.policy.database.assets
        release = assets.selection()
        release_reads = (
            "read verified staged release inputs when selected, otherwise download three pinned database manifests over host-side HTTPS"
            if target.profile == "isolated-network-local"
            else "download three pinned database manifests over host-side HTTPS"
        )
        health = (
            f"Verify private identity; {release_reads}, then read controller "
            "readiness and storage configuration; no desired-state mutation."
        )
        effects = {
            "apply": f"Verify owned healthy networking; {release_reads}, install cert-manager, CloudNativePG and Barman APIs and controllers, RBAC, webhooks, namespaces and local-retained StorageClass.",
            "health": health,
            "handoff": health,
            "qualify": (
                f"Check healthy ownership; {release_reads}. "
                f"Create neutral namespace {target.consumer}-database-qual and apply its admission resources. {_ADMISSION_WRITES} "
                "Perform disruptive persistence tests: create database and mount probe, restart the Pod, "
                "delete/recreate the CNPG operator Deployment, delete neutral owner/PVC and rebind retained PV. "
                f"{_OPERATOR_REFETCH} Retain the fixtures."
            ),
        }[args.action]
        if spaces:
            effects += (
                f" Configure quotas and native admission for the selected database namespaces. {_ADMISSION_WRITES}"
                if args.action == "apply"
                else " Observe quotas and native admission for the selected database namespaces."
            )
        if target.profile == MINIMAL_PROFILE:
            effects = (
                f"Continue the admitted network qualification. {_MINIMAL_INPUTS} "
                "Install bounded cert-manager, CloudNativePG and Barman controllers, cluster-scoped CRDs, RBAC, webhook configurations, "
                "namespaces, retained StorageClass, issuer and Certificates. Perform serial stop-before-start "
                f"controller replacements. {_MINIMAL_RECOVERY_WRITES} Retain private receipt and fixtures. No database or PVC."
            )
        return {
            "action": args.action,
            "execution": "not-performed",
            "cluster": target.name,
            "context": target.context,
            "dockerContext": target.docker_context,
            "profile": target.profile,
            "httpsPort": target.https_port,
            "kubeconfigReference": str(target.path("kubeconfig")),
            "mutations": effects,
            "approval": (
                "Explicit qualification approval required; --execute, original --request and --host-id"
                if target.profile == MINIMAL_PROFILE
                else "Explicit approval required for this action and target; --execute"
            ),
            "assets": release,
            "storageClass": assets.storage_class(target, release=release),
        }

    def _execute(self, target: Target, action: str, spaces: tuple[str, ...]) -> Document:
        if action == "qualify":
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
