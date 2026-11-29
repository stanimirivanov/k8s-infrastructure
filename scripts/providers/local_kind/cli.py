"""Preview or operate an isolated local kind target."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from ...node_capacity import POLICY, envelope
from . import lifecycle
from .profile import (
    MINIMAL_PROFILE,
    PROFILES,
    TRANSITION_TEST_PROFILE,
    Target,
    configuration,
    load_profile,
)

_DESCRIPTION = "Preview or explicitly operate the reviewed isolated-local consumer profile."


def preview(action: str, target: Target) -> dict:
    """Build an offline preview from the reviewed profile."""
    load_profile(name=target.profile)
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
        "kindConfiguration": configuration(target),
        "resourceBudgets": load_profile(name=target.profile),
        "capacityPolicy": POLICY,
        "schedulerEnvelopes": {
            role: envelope(budget)
            for role, budget in load_profile(name=target.profile)["nodes"].items()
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
            {"testOnly": True, "qualificationScope": "disposable memory-transition protocol only"}
            if target.profile == TRANSITION_TEST_PROFILE
            else {}
        ),
        **(
            {"fullInstallationQualification": "pending; separate live acceptance required"}
            if target.profile == "isolated-network-full-local"
            else {}
        ),
    }


def main(argv: list[str] | None = None) -> int:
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
            result = preview(args.action, target)
        elif args.action == "down":
            lifecycle.down(target, args.confirm_delete)
            result = {"cluster": target.name, "outcome": "removed"}
        elif args.action in {"health", "handoff"}:
            result = lifecycle.health(target)
        elif args.action == "ensure":
            result = lifecycle.ensure(target)
        else:
            result = lifecycle.create(target)
        print(json.dumps(result, indent=2))
    except (OSError, json.JSONDecodeError, yaml.YAMLError):
        # Report a safe error because parsing can quote private state.
        print(
            "Consumer lifecycle refused or incomplete; inspect selected target and retained private state."
        )
        return 1
    except ValueError as error:
        print(f"Consumer lifecycle: {error}")
        return 1
    return 0
