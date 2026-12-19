"""Preview or operate an isolated local kind target."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ._lifecycle import Lifecycle
from ._profile import MINIMAL_PROFILE, PROFILES, TRANSITION_TEST_PROFILE, Target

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
        return {
            "action": action,
            "consumer": target.consumer,
            "cluster": target.name,
            "context": target.context,
            "dockerContext": target.docker_context,
            "kubeconfigReference": str(target.path("kubeconfig")),
            "kindConfiguration": profiles.render(target, profile),
            "resourceBudgets": profile,
            "capacityPolicy": profiles.capacity.POLICY,
            "schedulerEnvelopes": {
                role: profiles.capacity.envelope(budget)
                for role, budget in profile["nodes"].items()
            },
            "mutations": {
                "up": "Create only the absent named cluster and reserve private identity files; bound owned nodes; inspect/backup/update private kubelet configs and restart kubelets to correct allocatable before readiness",
                "ensure": "Create only when cluster and state are absent, including explicit kubelet capacity configuration; otherwise only verify exact healthy ownership",
                "health": "Observe owned cluster identity, readiness and capacity; no desired-state mutation",
                "handoff": "Observe public capability metadata after exact ownership/readiness checks",
                "down": "Permanently delete only the confirmed owned cluster and its dedicated state files",
            }[action],
            "execution": "not-performed",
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

    def main(self, argv: list[str] | None = None) -> int:
        """Run the consumer command and return its exit status."""
        parser = argparse.ArgumentParser(description=_DESCRIPTION)
        parser.add_argument("action", choices=("up", "ensure", "health", "handoff", "down"))
        parser.add_argument("--profile", choices=PROFILES, required=True)
        parser.add_argument("--consumer", required=True)
        parser.add_argument("--docker-context", required=True)
        parser.add_argument("--state-root", type=Path, required=True)
        parser.add_argument("--https-port", type=int)
        parser.add_argument("--execute", action="store_true")
        parser.add_argument("--confirm-delete")
        args = parser.parse_args(argv)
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
