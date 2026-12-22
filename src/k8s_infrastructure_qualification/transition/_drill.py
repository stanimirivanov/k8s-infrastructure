"""Stop disposable transitions at explicit effect boundaries."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from k8s_infrastructure_provider.isolated import Target
    from k8s_infrastructure_provider.transition import Command, Journal

type Document = dict[str, Any]
_DESCRIPTION = "Explicit disposable-only stops at real transition effect boundaries."

CHECKPOINTS = tuple(
    f"{role}-{effect}"
    for role in ("control-plane", "worker")
    for effect in ("cap", "write", "restart")
) + ("owner-commit",)


class _Stopped(Exception):
    """Signal a deliberate stop after the selected effect succeeds."""


@dataclass
class Drill:
    """Stop one authorized disposable apply after the selected successful effect."""

    command: Command
    CHECKPOINTS = CHECKPOINTS

    @property
    def store(self) -> Journal:
        """Read evidence through the same provider journal as recovery."""
        return self.command.transition.store

    def preview(self, target: Target, successor_profile: str, checkpoint: str) -> Document:
        """Build the drill preview without reading private state."""
        if not target.consumer.startswith("qual-") or checkpoint not in CHECKPOINTS:
            raise ValueError("Drill requires a disposable qual- target and a fixed checkpoint")
        return {
            **self.store.review.preview(target, successor_profile=successor_profile),
            "checkpoint": checkpoint,
            "effects": "Run the guarded transition on a fresh disposable predecessor; stop after the selected successful native effect before advancing its journal intention",
            "recovery": "Not performed; preserve state, inspect and obtain separate exact recovery approval",
            "liveInterruptionQualification": "pending",
            "exclusions": [
                "automatic recovery",
                "rollback",
                "cleanup",
                "cluster creation/deletion",
            ],
        }

    def interrupt(
        self,
        target: Target,
        request: Document,
        successor_profile: str,
        checkpoint: str,
        confirmation: str,
    ) -> Document:
        """Stop the ordinary protocol after the selected native effect.

        Invoke the callback only after a successful effect. Propagate
        unrelated command failures so they cannot count as drill evidence.
        """
        self.preview(target, successor_profile, checkpoint)
        if confirmation != target.name:
            raise ValueError(
                "Exact disposable scheduling/configuration quiescence confirmation required"
            )
        request = self.store.review.validate_request(target, request)
        if (
            request["successorDigest"]
            != self.store.review.profiles.identity(
                self.store.review.paired(target, successor_profile=successor_profile)
            )["profileDigest"]
        ):
            raise ValueError("Drill successor differs from the reviewed request")
        if any(
            self.store.exists(target.path(suffix))
            for suffix in ("transition.json", "transition.lock")
        ):
            raise ValueError("Drill requires fresh transition history; preserve existing state")

        reached = False

        def stop(effect: str, role: str | None) -> None:
            nonlocal reached
            observed = f"{role}-{effect}" if role is not None else effect
            if observed == checkpoint:
                reached = True
                raise _Stopped

        try:
            self.command.transition.execute(target, request, "apply", after_effect=stop)
        except _Stopped:
            if not reached:
                raise ValueError("Drill did not reach its selected checkpoint") from None
            return self._evidence(target, request, checkpoint)
        raise ValueError("Selected drill checkpoint was not reached; preserve state")

    def main(self, argv: list[str] | None = None) -> int:
        """Preview or stop one explicitly selected disposable transition."""
        parser = argparse.ArgumentParser(description=_DESCRIPTION)
        parser.add_argument("action", choices=("preview", "interrupt"))
        self.command.add_target(parser)
        parser.add_argument(
            "--successor-profile", choices=self.command.SUCCESSORS, default=self.command.SUCCESSOR
        )
        parser.add_argument("--checkpoint", choices=CHECKPOINTS, required=True)
        parser.add_argument("--request", type=Path)
        parser.add_argument("--confirm-quiesced")
        parser.add_argument("--execute", action="store_true")
        args = parser.parse_args(argv)
        try:
            target = self.command.target(args)
            result = self.preview(target, args.successor_profile, args.checkpoint)
            if args.execute:
                if (
                    args.action != "interrupt"
                    or args.request is None
                    or args.confirm_quiesced != target.name
                ):
                    raise ValueError("Explicit interruption, request and exact quiescence required")
                request = json.loads(self.store.read_request(args.request, 16384))
                result = self.interrupt(
                    target, request, args.successor_profile, args.checkpoint, args.confirm_quiesced
                )
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
            return 0
        except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError):
            sys.stdout.write(
                "Disposable transition drill refused or incomplete; preserve private state; details withheld.\n"
            )
            return 1

    def _evidence(self, target: Target, request: Document, checkpoint: str) -> Document:
        journal = self.store.load(target, request)
        if checkpoint == "owner-commit":
            valid = journal["phase"] == "finalizing" and all(
                stage == "verified" for stage in journal["stages"].values()
            )
            valid = valid and self.store.read(
                target.path("owner.json")
            ) == self.command.transition.successor_owner(target, journal)
        else:
            role, effect = checkpoint.rsplit("-", 1)
            expected = {"cap": "cap-intent", "write": "write-intent", "restart": "restart-intent"}
            valid = journal["phase"] == "nodes" and journal["stages"][role] == expected[effect]
            valid = (
                valid
                and self.store.read(target.path("owner.json"))
                == journal["predecessorOwner"].encode()
            )
        if not valid:
            raise ValueError(
                "Drill journal or ownership differs from the selected boundary"
            ) from None
        return {
            "execution": "interrupted-as-requested",
            "cluster": target.name,
            "operationId": request["operationId"],
            "providerRevision": request["providerRevision"],
            "requestHash": journal["requestHash"],
            "checkpoint": checkpoint,
            "phase": journal["phase"],
            "stages": journal["stages"],
            "journalReference": str(target.path("transition.json")),
            "liveRecoveryQualification": "pending; separate inspect and recovery approval required",
            "fullInstallationQualification": "pending",
        }
