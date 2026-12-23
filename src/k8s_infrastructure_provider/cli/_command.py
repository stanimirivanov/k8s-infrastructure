"""Installed command discovery. Live execution stays in the reviewed checkout."""

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from . import _rehearsal
from ._options import Once

_GUIDE = """Choose the owner before operating a target:
  Disposable       disposable preview /absolute/path/selection.toml
                   disposable preflight SELECTION CHECKOUT reads the local host.
                   disposable stage SELECTION CHECKOUT --execute downloads release inputs.
                   Installation needs the checkout.
  Rehearsal        preview describes historical OpenTofu targets only.
  Base             Local kind lifecycle (docs/local-kind.md).
  Registered       bash clusters/local-kind/registered-kind/run.sh --help
                   Optional: just --list kind (docs/registered-kind-targets.md).
  Retained         Review evidence first (docs/retained-profile-transition.md).
  Consumer-pinned  Use the environment's immutable provider selection.

A registered plan accesses the host. Apply and destroy need separate approvals.
Preview is offline. Register reserves private paths and observes the selected Docker daemon.
"""


def main(
    argv: Sequence[str] | None = None,
    *,
    preflight: Callable[[Path, Path], dict[str, Any]] | None = None,
    stage: Callable[[Path, Path], dict[str, Any]] | None = None,
) -> int:
    """List routes by default. Only an explicit registered operation enters the selected checkout."""
    parser = argparse.ArgumentParser(
        prog="k8s-infrastructure",
        allow_abbrev=False,
        description="Discover laptop Kubernetes targets without accessing them.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_GUIDE,
    )
    commands = parser.add_subparsers(required=True, dest="command")
    routes = {
        "register": ("target", "environment", "candidate"),
        "bootstrap": ("target", "environment"),
        "plan": ("target", "environment"),
        "apply": ("target", "plan", "sha256", "approver", "approval_utc"),
        "plan-destroy": ("target", "environment"),
        "destroy": ("target", "plan", "sha256", "approver", "approval_utc"),
        "verify": ("target", "plan"),
    }
    for name, positionals in routes.items():
        command = commands.add_parser(
            name, help=f"{name} a registered kind target", allow_abbrev=False
        )
        command.add_argument(
            "--provider", required=True, action=Once, help="reviewed provider checkout (once)"
        )
        for field in positionals:
            command.add_argument(field)
    disposable = commands.add_parser(
        "disposable",
        help="preview, check or stage an isolated-network-local sandbox",
        allow_abbrev=False,
        description="Preview offline. Preflight reads local tools and Docker. Stage writes verified release files and may download upstream bytes.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Use a dedicated mode-0700 state root and a mode-0600 selection.toml:
version = 1
profile = "isolated-network-local"
consumer = "sandbox"
docker_context = "default"
https_port = 18443

Repeat after reconnecting. Staging never creates a cluster.
See README.md#preview-a-disposable-selection for ownership and recovery.""",
    )
    disposable.add_argument("action", choices=["preview", "preflight", "stage"])
    disposable.add_argument(
        "--execute", action="count", default=0, help="required once for stage only"
    )
    disposable.add_argument("selection", type=Path, help="absolute path to selection.toml")
    disposable.add_argument(
        "checkout", type=Path, nargs="?", help="absolute provider root for stage or preflight"
    )
    preview = commands.add_parser(
        "preview", help="describe an offline kind rehearsal", allow_abbrev=False
    )
    _rehearsal.add_arguments(preview)
    arguments = sys.argv[1:] if argv is None else argv
    if not arguments:
        parser.print_help()
        return 0
    args = parser.parse_args(arguments)
    if args.command == "disposable":
        return _disposable(parser, args, stage if args.action == "stage" else preflight)
    if args.command in routes:
        launcher = Path(args.provider).resolve() / "clusters/local-kind/registered-kind/run.sh"
        if not launcher.is_file():
            parser.error("Select the provider checkout root.")
        os.execv(  # noqa: S606  Fixed interpreter and an explicit checkout, without shell expansion.
            "/bin/bash",
            [
                "bash",
                str(launcher),
                args.command,
                *(getattr(args, field) for field in routes[args.command]),
            ],
        )
    return _rehearsal.preview(args)


def _disposable(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    operation: Callable[[Path, Path], dict[str, Any]] | None,
) -> int:
    try:
        if args.execute != int(args.action == "stage"):
            parser.error("Use --execute exactly once for stage and never for preview or preflight")
        if args.action != "preview":
            if operation is None or args.checkout is None or not args.checkout.is_absolute():
                parser.error("Use the installed command with SELECTION and /absolute/provider/root")
            result = operation(args.selection, args.checkout)
        else:
            if args.checkout is not None:
                parser.error("Preview takes only the selection file")
            from ..capacity import policy  # noqa: TID252  Compose installed profile policy.
            from ..isolated import preview_disposable  # noqa: TID252  Use the public operation.

            result = preview_disposable(args.selection, policy)
    except ValueError as error:
        sys.stderr.write(f"{error}\n")
        return 1
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return int(bool(result.get("blockers")))
