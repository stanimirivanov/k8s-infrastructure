"""Argument cardinality for installed and checkout commands."""

import argparse
from collections.abc import Iterable
from functools import partial
from pathlib import Path
from typing import Any


class Once(argparse.Action):
    """Reject empty and repeated selections before converting paths or dispatching."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        if option_string:
            repeated = (
                parser.record(self.dest)
                if isinstance(parser, CheckoutParser)
                else getattr(namespace, self.dest) is not None
            )
            if repeated or values == "":
                parser.error(f"Supply {option_string} only once with a non-empty value.")
        setattr(namespace, self.dest, True if self.nargs == 0 else values)


class CheckoutParser(argparse.ArgumentParser):
    """Parse full operator options once per invocation, preserving explicit append actions."""

    def __init__(self, *, description: str | None) -> None:
        super().__init__(description=description, allow_abbrev=False)
        self._confirmation: tuple[argparse.Action, tuple[str, ...]] | None = None
        self.register("action", None, Once)
        self.register("action", "store_true", partial(Once, nargs=0, default=False))
        self.register("type", Path, _path)

    def add_confirmation(self, option: str, *actions: str) -> None:
        """Bind the command's confirmation to the actions that consume it."""
        self._confirmation = (self.add_argument(option), actions)

    def record(self, dest: str) -> bool:
        """Return whether this option was already supplied in the current parse."""
        if dest in self._seen:
            return True
        self._seen.add(dest)
        return False

    def parse_known_args(
        self, args: Iterable[str] | None = None, namespace: Any = None
    ) -> tuple[Any, list[str]]:
        """Track occurrences independently of defaults and the returned Namespace."""
        self._seen: set[str] = set()
        parsed, rest = super().parse_known_args(args, namespace)
        if self._confirmation:
            option, actions = self._confirmation
            if option.dest in self._seen and parsed.action not in actions:
                self.error(f"Use {option.option_strings[0]} only with {', '.join(actions)}.")
        return parsed, rest


def _path(value: str) -> Path:
    if not value:
        raise argparse.ArgumentTypeError("Supply a non-empty path.")
    return Path(value)


def delegation_parser(description: str | None) -> CheckoutParser:
    """Build the minimal-demo delegation parser for the frozen checkout caller."""
    parser = CheckoutParser(description=description)
    parser.add_argument("action", choices=("configure", "health", "qualify", "job", "withdraw"))
    parser.add_argument("--consumer", required=True)
    parser.add_argument("--docker-context")
    parser.add_argument("--state-root", type=Path)
    parser.add_argument("--https-port", type=int)
    parser.add_argument("--registered-cluster", help="render for the exact kind-baseline name")
    parser.add_argument("--operation", type=Path)
    parser.add_argument("--request", type=Path)
    parser.add_argument("--host-id")
    parser.add_confirmation("--confirm-target", "configure", "health", "qualify", "withdraw")
    parser.add_argument("--execute", action="store_true")
    return parser
