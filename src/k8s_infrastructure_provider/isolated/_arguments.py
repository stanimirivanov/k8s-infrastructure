"""Parse the three isolated target commands before any target or tool access."""

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, Never

from ._profile import MINIMAL_PROFILE, NETWORK_PROFILES, PROFILES

_ACTIONS = {
    "consumer_kind": ("up", "ensure", "health", "handoff", "down"),
    "network": ("asset-check", "apply", "health", "handoff", "qualify", "remove"),
    "database": ("asset-check", "apply", "health", "handoff", "qualify"),
}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        """Avoid echoing private values from native parser diagnostics."""
        super().error(
            "Check --help for required arguments and valid values. Use each full option only once."
        )


class _Once(argparse.Action):
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        if getattr(namespace, self.dest) is not self.default:
            parser.exit(2, f"Use {option_string} only once. Check --help.\n")
        setattr(namespace, self.dest, True if self.nargs == 0 else values)


def parse_target(
    command: Literal["consumer_kind", "network", "database"],
    description: str | None,
    argv: Sequence[str] | None,
) -> argparse.Namespace:
    """Keep target selection and explicit authority single-valued per invocation."""
    parser = _Parser(description=description, allow_abbrev=False)
    parser.add_argument("action", choices=_ACTIONS[command])
    required = command == "consumer_kind"
    profiles = PROFILES if required else (*NETWORK_PROFILES, MINIMAL_PROFILE)
    parser.add_argument("--profile", action=_Once, choices=profiles, required=required)
    parser.add_argument("--consumer", action=_Once, required=required)
    parser.add_argument("--docker-context", action=_Once, required=required)
    parser.add_argument("--state-root", action=_Once, type=Path, required=required)
    parser.add_argument("--https-port", action=_Once, type=int)
    if command != "consumer_kind":
        parser.add_argument("--request", action=_Once, type=Path)
        parser.add_argument("--host-id", action=_Once)
    if command == "network":
        parser.add_argument("--hostname", action=_Once)
    if command == "database":
        parser.add_argument("--delegation", action=_Once, type=Path)
    else:
        parser.add_argument("--confirm-delete", action=_Once)
    parser.add_argument("--execute", action=_Once, nargs=0, default=False)
    args = parser.parse_args(argv)
    removing = args.action in {"down", "remove"}
    confirmation = getattr(args, "confirm_delete", None)
    needs_confirmation = removing and args.execute
    exact = removing and args.consumer and confirmation == f"{args.consumer}-local"
    if (confirmation is not None or needs_confirmation) and not exact:
        parser.exit(
            2,
            "Use --confirm-delete only for removal with the exact <consumer>-local name. "
            "Check --help.\n",
        )
    return args
