"""Prepare and operate the selected minimal-demo Argo controllers."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .. import resource_peaks, runtime  # noqa: TID252  Use the selected archive.
from ..cli import CheckoutParser  # noqa: TID252  Use the selected checkout.
from ..delegated_argo import load_delegation  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from . import _inventory
from ._receipts import ACTIONS

type Document = dict[str, Any]


read_bounded = isolated.read_bounded
MINIMAL_PROFILE = isolated.MINIMAL_PROFILE


@dataclass(frozen=True)
class Command:
    """Preview without I/O to the cluster and require explicit execution."""

    identity: Callable[[Target], dict[str, str]]
    selection: Callable[[], dict[str, dict[str, str]]]
    operate: Callable[..., Document]
    cycle: Callable[[argparse.Namespace], int]

    def main(self, argv: list[str] | None = None) -> int:
        """Preview by default and return 1 for refused or incomplete actions."""
        args = self._parse(argv)
        if args.action == "cycle":
            return self.cycle(args)
        try:
            result = self._run(args)
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
            return int(result.get("phase") == "incomplete")
        except (runtime.CommandFailure, TimeoutError, KeyboardInterrupt) as error:
            sys.stdout.write(
                json.dumps({"failure": runtime.evidence(error, args.action, "incomplete")}) + "\n"
            )
        except (json.JSONDecodeError, yaml.YAMLError, OSError, TypeError, KeyError):
            sys.stdout.write(
                "Minimal Argo input, evidence or command failed. Private details withheld.\n"
            )
        except ValueError as error:
            sys.stdout.write(f"Minimal Argo refused or incomplete. {error}\n")
        return 1

    def _parse(self, argv: list[str] | None) -> argparse.Namespace:
        parser = CheckoutParser(description=__doc__)
        parser.add_argument("action", choices=ACTIONS)
        parser.add_argument("--consumer", required=True)
        parser.add_argument("--docker-context", required=True)
        parser.add_argument("--state-root", type=Path, required=True)
        parser.add_argument("--https-port", type=int)
        parser.add_argument("--delegation", type=Path, required=True)
        parser.add_argument("--timeout-seconds", type=int)
        parser.add_argument("--request", type=Path)
        parser.add_argument("--host-id")
        parser.add_argument("--peak-receipt", type=Path)
        parser.add_argument("--confirm-target")
        parser.add_argument("--execute", action="store_true")
        parser.add_argument("--staging-receipt", type=Path)
        parser.add_argument("--cycle-digest")
        parser.add_argument("--duration-seconds", type=int)
        parser.add_argument("--interval-seconds", type=int)
        parser.add_argument("--approval-seconds", type=int)
        args = parser.parse_args(argv)
        if args.action == "cycle":
            return args
        if any(
            value is not None
            for value in (
                args.staging_receipt,
                args.cycle_digest,
                args.duration_seconds,
                args.interval_seconds,
                args.approval_seconds,
            )
        ):
            parser.error("Measured window and approval options are only available for cycle")
        if args.timeout_seconds is None:
            args.timeout_seconds = 300
        return args

    def _run(self, args: argparse.Namespace) -> Document:
        target = Target(
            args.consumer, args.docker_context, args.state_root, MINIMAL_PROFILE, args.https_port
        )
        delegation = load_delegation(args.delegation, target)
        if not 10 <= args.timeout_seconds <= 900:
            raise ValueError("Choose a lifecycle deadline of 10 to 900 seconds")
        if not args.execute:
            result = {
                "action": args.action,
                **self.identity(target),
                "execution": "not-performed",
                "delegationDigest": delegation.digest,
                "timeoutSeconds": args.timeout_seconds,
                "assetSelection": self.selection(),
                "requiredWorkerImages": _inventory.required_images(),
            }
        else:
            if args.confirm_target != target.name:
                raise ValueError("Execution requires exact --confirm-target matching this cluster")
            with redirect_stdout(sys.stderr), resource_peaks.operation_limit(args.timeout_seconds):
                request = json.loads(read_bounded(args.request)) if args.request else None
                result = self.operate(
                    target,
                    delegation,
                    args.action,
                    args.timeout_seconds,
                    request=request,
                    host_id=args.host_id,
                    peak_receipt=args.peak_receipt,
                )
        return result
