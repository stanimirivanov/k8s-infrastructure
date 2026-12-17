"""Installed command discovery. Live execution stays in the reviewed checkout."""

import argparse
import sys
from collections.abc import Sequence

from . import _rehearsal

_GUIDE = """Choose the owner before operating a target:
  Base             Local kind lifecycle (docs/local-kind.md).
  Registered       bash clusters/local-kind/registered-kind/run.sh --help
                   Optional: just --list kind (docs/registered-kind-targets.md).
  Retained         Review evidence first (docs/retained-profile-transition.md).
  Consumer-pinned  Use the environment's immutable provider selection.

A registered plan accesses the host. Apply and destroy need separate approvals.
This command only previews the rehearsal in docs/kind-iac-rehearsal.md.
"""


def main(argv: Sequence[str] | None = None) -> int:
    """List routes by default. Never dispatch a live operation."""
    parser = argparse.ArgumentParser(
        prog="k8s-infrastructure",
        allow_abbrev=False,
        description="Discover laptop Kubernetes targets without accessing them.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_GUIDE,
    )
    preview = parser.add_subparsers(required=True).add_parser(
        "preview", help="describe an offline kind rehearsal", allow_abbrev=False
    )
    _rehearsal.add_arguments(preview)
    arguments = sys.argv[1:] if argv is None else argv
    if not arguments:
        parser.print_help()
        return 0
    return _rehearsal.preview(parser.parse_args(arguments))
