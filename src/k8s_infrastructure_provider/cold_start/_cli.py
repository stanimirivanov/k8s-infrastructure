"""Explicit, admitted minimal-demo cold bootstrap; no CNI or consumer handoff."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..cli import CheckoutParser  # noqa: TID252  Use the selected checkout.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ._bootstrap import Bootstrap
from ._checks import preview
from ._preparation import Preparation
from ._types import Document


class Staging(Protocol):
    """Bind the separate image staging operation to the selected checkout."""

    def __call__(
        self, attempt: Path, phase: str, inventory_path: Path, *, approved_digest: str | None
    ) -> Document: ...


@dataclass
class Command:
    """Dispatch cold operations and the separately approved staging continuation."""

    provider: Bootstrap
    stage_images: Staging

    def _prepare_inputs(self, args: argparse.Namespace) -> tuple[Document, bool]:
        target_fields = (
            args.consumer,
            args.docker_context,
            args.https_port,
            args.request,
            args.host_id,
            args.confirm_delete,
        )
        if args.action == "stage-images":
            if (
                args.state_root is None
                or args.phase is None
                or args.inventory is None
                or any(
                    v is not None for v in (*target_fields, args.selection, args.provider_checkout)
                )
                or args.execute != (args.inventory_digest is not None)
            ):
                raise ValueError(
                    "Staging requires the prepared attempt, phase and reviewed inventory"
                )
            result = self.stage_images(
                args.state_root, args.phase, args.inventory, approved_digest=args.inventory_digest
            )
            return result, bool(args.execute and result["status"] != "staged")
        _validate_flags(args)
        if (
            len(args.selection or ()) != 1
            or len(args.provider_checkout or ()) != 1
            or any(v is not None for v in (*target_fields, args.state_root))
        ):
            raise ValueError("Preparation requires one selection and its provider checkout")
        result = Preparation(self.provider).prepare(
            args.selection[0], args.provider_checkout[0], execute=args.execute
        )
        return result, bool(args.execute and not result["liveAdmission"])

    def main(self, argv: list[str] | None = None) -> int:
        args = _arguments(argv)
        try:
            if args.action in {"stage-images", "prepare"}:
                result, failed = self._prepare_inputs(args)
                sys.stdout.write(json.dumps(result, indent=2) + "\n")
                return int(failed)
            _validate_flags(args)
            if args.action == "source-digest":
                sys.stdout.write(self.provider.source_digest() + "\n")
                return 0
            if not args.consumer or not args.docker_context or not args.state_root:
                raise ValueError("Explicit target required")
            target = Target(
                args.consumer, args.docker_context, args.state_root, "minimal-demo", args.https_port
            )
            if not args.execute:
                result = preview(target, args.action)
            elif args.action == "down":
                result = self.provider.down(target, args.confirm_delete)
            else:
                if not args.request or not args.host_id:
                    raise ValueError("Fresh admission inputs required")
                request = json.loads(isolated.read_bounded(args.request))
                result = (
                    self.provider.qualify if args.action == "qualify" else self.provider.create
                )(target, request, args.host_id)
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
            return 0
        except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001  Keep private provider output out of failure receipts.
            sys.stdout.write(
                json.dumps(
                    {
                        "failure": failure.evidence(
                            error,
                            "preflight",
                            "invalid-configuration"
                            if isinstance(error, ValueError)
                            else "internal-defect",
                        ),
                        "nextInspection": "Check the failed phase; inspect private receipts if ownership was reserved.",
                    }
                )
                + "\n"
            )
            return 1


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = CheckoutParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("create", "qualify", "down", "source-digest", "prepare", "stage-images"),
    )
    parser.add_argument("--consumer")
    parser.add_argument("--docker-context")
    parser.add_argument("--state-root", type=Path)
    parser.add_argument("--https-port", type=int)
    parser.add_argument("--request", type=Path)
    parser.add_argument("--host-id")
    parser.add_confirmation("--confirm-delete", "down")
    parser.add_argument("--selection", type=Path, action="append")
    parser.add_argument("--provider-checkout", type=Path, action="append")
    parser.add_argument("--phase", choices=("network", "database", "delegation", "argo"))
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--inventory-digest")
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args(argv)


def _validate_flags(args: argparse.Namespace) -> None:
    if any(v is not None for v in (args.phase, args.inventory, args.inventory_digest)):
        raise ValueError("Phase and inventory are image staging inputs")
    if args.action != "prepare" and (
        args.selection is not None or args.provider_checkout is not None
    ):
        raise ValueError("Selection and provider checkout are preparation inputs")
