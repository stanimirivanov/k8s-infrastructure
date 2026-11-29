"""Discover and run repository engineering checks."""

import argparse
import sys
import tomllib
from importlib import import_module
from pathlib import Path

from .manifest import check_metadata_errors, compatibility_errors, pairing_errors

MANIFEST = Path(__file__).with_name("manifest.toml")


def main() -> int:
    """Run a harness command using the process arguments.

    Returns:
        Zero for success or a failing status for invalid metadata or
        check violations.

    Raises:
        SystemExit: If argument parsing prints help or rejects input.
    """
    parser = argparse.ArgumentParser(prog="python -m harness", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list registered checks and their stages")
    explain = commands.add_parser("explain", help="describe a check without running it")
    explain.add_argument("check")
    run = commands.add_parser("check", help="run a registered check")
    run.add_argument("check")
    run.add_argument("--pr-event", action="store_true", help="also validate PR metadata")
    commands.add_parser("lint", help="validate manifest entries and documentation references")
    args = parser.parse_args()

    try:
        with MANIFEST.open("rb") as source:
            manifest = tomllib.load(source)
    except (OSError, ValueError) as error:
        print(f"harness/manifest.toml: {error}", file=sys.stderr)
        return 1

    checks = manifest.get("checks", {})
    compatibility = manifest.get("compatibility", {})
    errors = check_metadata_errors(checks)
    if not errors and args.command in {"check", "lint"}:
        errors = compatibility_errors(checks, compatibility)
    if not errors and args.command == "lint":
        errors = pairing_errors(MANIFEST.resolve().parents[1], checks, compatibility)
    if errors:
        for error in errors:
            print(f"harness/manifest.toml: {error}", file=sys.stderr)
        return 1
    if args.command == "lint":
        print("Harness manifest is valid.")
        return 0

    if args.command != "list":
        if args.check not in checks:
            parser.error(f"unknown check {args.check!r}")
        check = checks[args.check]
        if args.command == "check":
            dispatch = check["dispatch"]
            if args.pr_event and dispatch != "harness.repository_policy":
                run.error("--pr-event requires the repository-policy check")
            command = import_module(dispatch).main
            if dispatch == "harness.repository_policy":
                status = command(["--pr-event"] if args.pr_event else [])
            else:
                status = command()
            if status:
                print(f"{args.check}: see {check.get('guide', '-')}", file=sys.stderr)
                print(f"  Remediation: {check.get('remediation', '-')}", file=sys.stderr)
            return status
        checks = {args.check: check}
    for check_id, check in checks.items():
        print(f"{check_id}: {check['description']}")
        print(f"  Category: {check['category']}")
        print(f"  Stages: {', '.join(check['stages'])}")
        print(f"  Guide: {check.get('guide', '-')}")
        print(f"  Remediation: {check.get('remediation', '-')}")
        print(f"  Prerequisites: {check['prerequisites']}")
        print(f"  Blocking: {'yes' if check['blocking'] else 'no'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
