"""Installed command discovery. Live execution stays in the reviewed checkout."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from ..capacity import policy  # noqa: TID252  Compose installed profile policy.
from ..isolated import preview_disposable  # noqa: TID252  Use the public operation.
from . import _rehearsal

_GUIDE = """Choose the owner before operating a target:
  Disposable       disposable preview /absolute/path/selection.toml
                   Installed offline preview only. Installation needs the checkout.
  Rehearsal        preview describes historical OpenTofu targets only.
  Base             Local kind lifecycle (docs/local-kind.md).
  Registered       bash clusters/local-kind/registered-kind/run.sh --help
                   Optional: just --list kind (docs/registered-kind-targets.md).
  Retained         Review evidence first (docs/retained-profile-transition.md).
  Consumer-pinned  Use the environment's immutable provider selection.

A registered plan accesses the host. Apply and destroy need separate approvals.
Preview is offline. Register reserves private paths and observes the selected Docker daemon.
"""


def main(argv: Sequence[str] | None = None) -> int:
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
            "--provider", required=True, type=Path, help="reviewed provider checkout"
        )
        for field in positionals:
            command.add_argument(field)
    disposable = commands.add_parser(
        "disposable",
        help="preview an isolated-network-local sandbox",
        allow_abbrev=False,
        description="Read a private selection offline. No checkout, host discovery or approval.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Use a dedicated mode-0700 state root and a mode-0600 selection.toml:
version = 1
profile = "isolated-network-local"
consumer = "sandbox"
docker_context = "default"
https_port = 18443

Repeat the same command after reconnecting. No live execution.
See README.md#preview-a-disposable-selection for ownership and recovery.""",
    )
    disposable.add_argument("action", choices=["preview"])
    disposable.add_argument("selection", type=Path, help="absolute path to selection.toml")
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
        try:
            result = preview_disposable(args.selection, policy)
        except ValueError as error:
            sys.stderr.write(f"{error}\n")
            return 1
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
        return 0
    if args.command in routes:
        launcher = args.provider.resolve() / "clusters/local-kind/registered-kind/run.sh"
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
