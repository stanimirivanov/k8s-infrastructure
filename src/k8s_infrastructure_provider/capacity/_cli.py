"""Explicit, ownership-checked allocatable reconciliation for isolated kind nodes."""

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from ..cli import CheckoutParser  # noqa: TID252  Use the selected checkout.
from ..isolated import Target, compat  # noqa: TID252  Use the selected archive.
from ._repair import Document, Repair


@dataclass
class Command:
    """Dispatch only explicit actions, with qualification supplied by the caller."""

    repair: Repair
    plan: Callable[[Target], Document]
    qualify: Callable[[Target], Document]

    def main(self, argv: list[str] | None = None) -> int:
        """Preview capacity actions unless execution is explicit."""
        parser = CheckoutParser(description=__doc__)
        parser.add_argument("action", choices=("apply", "health", "qualify"))
        parser.add_argument("--consumer", required=True)
        parser.add_argument("--profile", required=True, choices=compat.PROFILES)
        parser.add_argument("--docker-context", required=True)
        parser.add_argument("--state-root", required=True, type=Path)
        parser.add_argument("--https-port", type=int)
        parser.add_argument("--execute", action="store_true")
        args = parser.parse_args(argv)
        try:
            target = Target(
                args.consumer, args.docker_context, args.state_root, args.profile, args.https_port
            )
            if args.action == "qualify":
                result = self.qualify(target) if args.execute else self.plan(target)
            elif not args.execute:
                result = self.repair.preview(target, args.action)
            elif args.action == "apply":
                with target.mutation():
                    result = self.repair.configure(target)
            else:
                self.repair.lifecycle.health(target)
                result = self.repair.measure(target)
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
            return 0
        except (OSError, ValueError, yaml.YAMLError, TypeError, KeyError):
            sys.stdout.write(
                "Capacity reconciliation refused or incomplete; retain node configs/backups and inspect the selected target; private details withheld.\n"
            )
            return 1
