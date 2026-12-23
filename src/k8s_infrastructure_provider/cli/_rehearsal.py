"""Share the original rehearsal vocabulary and offline decision."""

import argparse
import sys
from collections.abc import Sequence

from ._options import Once

__all__ = ["ACTIONS", "PROFILES", "RETAINED_ACTIONS", "parse_legacy"]

ACTIONS = (
    "preflight",
    "observe",
    "plan-create",
    "apply-create",
    "plan-repeat",
    "bootstrap",
    "plan-destroy",
    "apply-destroy",
    "recover",
)
PROFILES = {
    "pilot": ("perfeng-iac-pilot-74", "kind-74"),
    "retained-434": ("perfeng-retained-434", "kind-434"),
}
RETAINED_ACTIONS = {
    "preflight",
    "observe",
    "plan-create",
    "apply-create",
    "plan-repeat",
    "recover",
    "bootstrap",
}


def add_arguments(parser: argparse.ArgumentParser, *, legacy: bool = False) -> None:
    """Use the same action and profile choices for both routes."""
    parser.add_argument("action", choices=ACTIONS)
    action = "store" if legacy else Once
    parser.add_argument(
        "--profile", choices=PROFILES, action=action, default="pilot" if legacy else None
    )
    if legacy:
        parser.add_argument("--execute", action="store_true")
    parser.add_argument(
        "--plan-sha256", action=action, help=None if legacy else "apply input, ignored in preview"
    )
    parser.add_argument(
        "--expected-cluster-uid",
        action=action,
        help="Recorded kube-system UID for bootstrap"
        if legacy
        else "bootstrap input, ignored in preview",
    )


def _retirement_refused(args: argparse.Namespace) -> bool:
    return args.profile == "retained-434" and args.action not in RETAINED_ACTIONS


def preview(args: argparse.Namespace) -> int:
    """Describe the selected rehearsal without reading state or running tools."""
    if _retirement_refused(args):
        sys.stdout.write("Retirement of this retained profile requires a separate workflow.\n")
        return 1
    name, _ = PROFILES[args.profile or "pilot"]
    sys.stdout.write(
        f"Offline preview {args.action} on {name} using the laptop's default Docker daemon.\n"
    )
    return 0


def parse_legacy(argv: Sequence[str] | None) -> argparse.Namespace | int:
    """Return a completed status or the explicit request for checkout execution."""
    parser = argparse.ArgumentParser(
        description="Plan and provision registered local kind targets on the laptop's Docker daemon."
    )
    add_arguments(parser, legacy=True)
    args = parser.parse_args(argv)
    if not args.execute or _retirement_refused(args):
        return preview(args)
    return args
