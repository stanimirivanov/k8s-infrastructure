"""Preview or operate an isolated local kind target."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Any

import yaml

from ._arguments import parse_target
from ._lifecycle import Lifecycle
from ._profile import MINIMAL_PROFILE, NETWORK_PROFILES, TRANSITION_TEST_PROFILE, Capacity, Target

_DESCRIPTION = "Preview or explicitly operate the reviewed isolated-local consumer profile."


@dataclass
class Provider:
    """Serve the five consumer actions using one explicitly bound lifecycle."""

    lifecycle: Lifecycle

    def preview(self, action: str, target: Target) -> dict[str, Any]:
        """Build an offline preview from the reviewed profile."""
        profiles = self.lifecycle.profiles
        profile = profiles.load_profile(name=target.profile)
        for suffix in ("kubeconfig", "owner.json", "kind.yaml"):
            target.path(suffix)
        if target.profile == MINIMAL_PROFILE:
            raise ValueError(
                "minimal-demo requires scripts.minimal_bootstrap preview and explicit qualification"
            )
        return describe(
            action, target, profile, profiles.render(target, profile), profiles.capacity
        )

    def main(self, argv: list[str] | None = None) -> int:
        """Run the consumer command and return its exit status."""
        args = parse_target("consumer_kind", _DESCRIPTION, argv)
        try:
            target = Target(
                args.consumer, args.docker_context, args.state_root, args.profile, args.https_port
            )
            if not args.execute:
                result = self.preview(args.action, target)
            elif args.action == "down":
                self.lifecycle.down(target, args.confirm_delete)
                result = {"cluster": target.name, "outcome": "removed"}
            elif args.action in {"health", "handoff"}:
                result = self.lifecycle.health(target)
            elif args.action == "ensure":
                result = self.lifecycle.ensure(target)
            else:
                result = self.lifecycle.create(target)
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
        except (OSError, json.JSONDecodeError, yaml.YAMLError):
            # Report a safe error because parsing can quote private state.
            sys.stdout.write(
                "Consumer lifecycle refused or incomplete; inspect selected target and retained private state.\n"
            )
            return 1
        except ValueError as error:
            sys.stdout.write(f"Consumer lifecycle: {error}\n")
            return 1
        return 0


def describe(
    action: str,
    target: Target,
    profile: dict[str, Any],
    configuration: dict[str, Any],
    capacity: Capacity,
) -> dict[str, Any]:
    """Describe isolated effects without constructing a live lifecycle."""
    create = (
        "Check host prerequisites and vacancy; create only the absent named cluster. "
        "Reserve private owner.json, kind.yaml and kubeconfig; journal node IDs and cluster UID. "
        "Set node caps, inspect/backup/update private kubelet configs and restart kubelets."
    )
    if target.profile in NETWORK_PROFILES:
        create += (
            " Read the verified staged release inputs when selected, otherwise download the pinned "
            "Cilium chart and Gateway API/Cilium CRD manifests over host-side HTTPS (24 assets)."
            if target.profile == "isolated-network-local"
            else " Download the pinned Cilium chart and Gateway API/Cilium CRD manifests over host-side HTTPS (24 assets)."
        )
        create += " Install Cilium and Gateway API resources before readiness."
    else:
        create += " Use kindnet and kube-proxy."
    return {
        "action": action,
        "execution": "not-performed",
        "consumer": target.consumer,
        "cluster": target.name,
        "context": target.context,
        "dockerContext": target.docker_context,
        "profile": target.profile,
        "httpsPort": target.https_port,
        "kubeconfigReference": str(target.path("kubeconfig")),
        "mutations": {
            "up": create,
            "ensure": f"For an absent cluster and state: {create} Otherwise verify exact healthy ownership; no repair.",
            "health": "Read private identity and observe owned cluster readiness and capacity; no desired-state mutation.",
            "handoff": "Read private identity and observe ownership, readiness and capacity for handoff; no desired-state mutation.",
            "down": "Verify ownership, permanently delete only the confirmed owned cluster and node-local data, then remove its dedicated state files after confirmed absence.",
        }[action],
        "approval": (
            f"Separate deletion approval required; from the reviewed checkout run python -m scripts.consumer_kind down with the same target, --execute --confirm-delete {target.name}"
            if action == "down"
            else f"Explicit approval required; from the reviewed checkout run python -m scripts.consumer_kind {action} with the same target and --execute"
        ),
        "kindConfiguration": configuration,
        "resourceBudgets": profile,
        "capacityPolicy": capacity.POLICY,
        "schedulerEnvelopes": {
            role: capacity.envelope(budget) for role, budget in profile["nodes"].items()
        },
        **(
            {
                "testOnly": True,
                "qualificationScope": "disposable memory-transition protocol only",
            }
            if target.profile == TRANSITION_TEST_PROFILE
            else {}
        ),
        **(
            {"fullInstallationQualification": "pending; separate live acceptance required"}
            if target.profile == "isolated-network-full-local"
            else {}
        ),
    }
