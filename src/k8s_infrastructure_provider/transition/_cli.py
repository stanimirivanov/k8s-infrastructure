"""Operate a reviewed retained profile transition."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

from ..cli import CheckoutParser  # noqa: TID252  Use the selected checkout.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ._operations import Transition
from ._review import PREDECESSOR, SUCCESSOR, SUCCESSORS

_DESCRIPTION = "Preview, inspect, apply or explicitly recover the reviewed retained enlargement."


@dataclass
class Command:
    """Parse the original command and bind the selected transition."""

    transition: Transition
    parser = CheckoutParser
    SUCCESSORS = SUCCESSORS
    SUCCESSOR = SUCCESSOR

    @staticmethod
    def target(args: argparse.Namespace) -> Target:
        """Resolve the retained predecessor for both existing commands."""
        return Target(
            args.consumer, args.docker_context, args.state_root, PREDECESSOR, args.https_port
        )

    @staticmethod
    def add_target(parser: argparse.ArgumentParser) -> None:
        """Require the same explicit identity flags on both commands."""
        parser.add_argument("--consumer", required=True)
        parser.add_argument("--docker-context", required=True)
        parser.add_argument("--state-root", type=Path, required=True)
        parser.add_argument("--https-port", type=int, required=True)

    def main(self, argv: list[str] | None = None) -> int:
        """Preview or run one explicitly selected retained transition."""
        parser = CheckoutParser(description=_DESCRIPTION)
        parser.add_argument("action", choices=("preview", "inspect", "apply", "recover"))
        parser.add_argument("--successor-profile", choices=SUCCESSORS, default=SUCCESSOR)
        self.add_target(parser)
        parser.add_argument("--request", type=Path)
        parser.add_argument("--execute", action="store_true")
        parser.add_confirmation("--confirm-quiesced", "apply", "recover")
        args = parser.parse_args(argv)
        try:
            target = self.target(args)
            if not args.execute:
                result = self.transition.review.preview(
                    target, successor_profile=args.successor_profile
                )
            else:
                if args.action == "preview" or args.request is None:
                    raise ValueError(
                        "Executed transition requires inspect/apply/recover and reviewed request"
                    )
                if args.action in {"apply", "recover"} and args.confirm_quiesced != target.name:
                    raise ValueError(
                        "Explicit exact-target scheduling/configuration quiescence confirmation required"
                    )

                request = json.loads(self.transition.store.read_request(args.request, 16384))
                expected = self.transition.review.paired(
                    target, successor_profile=args.successor_profile
                )
                if (
                    not isinstance(request, dict)
                    or request.get("successorDigest")
                    != self.transition.review.profiles.identity(expected)["profileDigest"]
                ):
                    raise ValueError("CLI successor does not match the reviewed request")
                result = self.transition.execute(target, request, args.action)
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
            return 0
        except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError):
            sys.stdout.write(
                "Retained transition refused or incomplete; preserve private journal/backups and inspect the exact target; private details withheld.\n"
            )
            return 1
