"""Discover and run repository engineering checks."""

import argparse
import sys
import tomllib
from pathlib import Path

from .checks import manifest_errors, run_check
from .hosted_fixtures import ARTIFACT_FIXTURES, HOSTED_CHECKS, run_hosted_check, run_hosted_stage
from .manifest import STAGE_CHECKS, check_metadata_errors, compatibility_errors

MANIFEST = Path(__file__).with_name("manifest.toml")


def _manifest_failure(errors: list[str]) -> int:
    for error in errors:
        print(f"manifest-lint: harness/manifest.toml: {error}", file=sys.stderr)
    print("  Fix: Correct the manifest or restore the required stage checks.", file=sys.stderr)
    print("  Guide: docs/development/harness.md#manual-stages", file=sys.stderr)
    print("  Remediation: harness/README.md#repair-manual-stage-failures", file=sys.stderr)
    return 1


def _stage(root: Path, manifest: dict, stage: str) -> int:
    status = 0
    distinguish_incomplete = stage == "drift"
    for check_id, check in manifest["checks"].items():
        if stage not in check["stages"]:
            continue
        outcome = run_check(root, manifest, check_id, distinguish_incomplete=distinguish_incomplete)
        if outcome == 0:
            print(f"{check_id}: passed", flush=True)
        elif check["blocking"]:
            status = max(status, outcome)
    return status


def _metadata_errors(root: Path, manifest: dict, command: str) -> list[str]:
    checks = manifest.get("checks", {})
    compatibility = manifest.get("compatibility", {})
    errors = check_metadata_errors(checks)
    if not errors and command in {"check", "lint", "stage"}:
        errors = compatibility_errors(checks, compatibility)
    if not errors and command == "lint":
        errors = manifest_errors(root, manifest)
    return errors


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
    commands.add_parser(
        "adapters", help="report current compatibility routes and pinned callers as JSON"
    )
    commands.add_parser("check-export", help="compare a full uv export on stdin with uv.lock")
    commands.add_parser("doctor", help="check the local toolchain before bootstrap")
    commands.add_parser("list", help="list registered checks and their stages")
    explain = commands.add_parser("explain", help="describe a check without running it")
    explain.add_argument("check")
    run = commands.add_parser("check", help="run a registered check")
    run.add_argument("check")
    run.add_argument("--pr-event", action="store_true", help="also validate PR metadata")
    commands.add_parser("lint", help="validate manifest entries and documentation references")
    stage = commands.add_parser("stage", help="run an edit, commit, or drift stage")
    stage.add_argument("stage", choices=STAGE_CHECKS)
    hosted = commands.add_parser("hosted-check", help="stage inputs and run a hosted gate")
    hosted.add_argument("check", choices=HOSTED_CHECKS)
    hosted.add_argument("scratch_parent", type=Path)
    stage_fixture = commands.add_parser("hosted-stage", help="stage a reviewed hosted fixture")
    stage_fixture.add_argument("fixture", choices=("just", "kind-provider", *ARTIFACT_FIXTURES))
    stage_fixture.add_argument(
        "destination", type=Path, help="existing private destination directory"
    )
    stage_fixture.add_argument(
        "--download-timeout",
        type=int,
        choices=(60, 120),
        help="override the default download limit for kind, kubectl or baseline-argocd",
    )
    args = parser.parse_args()
    if args.command == "check-export":
        from .locked_export import check_export

        return check_export(MANIFEST.parents[1] / "uv.lock")
    if args.command == "doctor":
        from .doctor import run_doctor

        return run_doctor()
    if args.command == "hosted-stage":
        if args.download_timeout is not None and args.fixture not in ARTIFACT_FIXTURES:
            stage_fixture.error("--download-timeout requires kind, kubectl or baseline-argocd")
        return run_hosted_stage(args.fixture, args.destination, args.download_timeout)
    if args.command == "hosted-check":
        return run_hosted_check(args.check, args.scratch_parent)

    try:
        with MANIFEST.open("rb") as source:
            manifest = tomllib.load(source)
    except (OSError, ValueError) as error:
        return _manifest_failure([str(error)])

    checks = manifest.get("checks", {})
    root = MANIFEST.resolve().parents[1]
    errors = _metadata_errors(root, manifest, args.command)
    if errors:
        return _manifest_failure(errors)
    if args.command == "adapters":
        from .adapters import report

        return report(root, manifest)
    if args.command == "lint":
        print("Harness manifest is valid.")
        return 0
    if args.command == "stage":
        return _stage(root, manifest, args.stage)

    if args.command != "list":
        if args.check not in checks:
            parser.error(f"unknown check {args.check!r}")
        check = checks[args.check]
        if args.command == "check":
            if args.pr_event and check["dispatch"] != "harness.repository_policy":
                run.error("--pr-event requires the repository-policy check")
            return run_check(root, manifest, args.check, pr_event=args.pr_event)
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
