"""Preview admission offline or explicitly observe a bounded local Linux host."""

from __future__ import annotations

import argparse
import json
import subprocess  # noqa: S404  Classify bounded observation errors only.
import sys
import time
from pathlib import Path
from typing import Any

from ..cli import CheckoutParser  # noqa: TID252  Use the selected checkout.
from . import _observation as host_observation
from . import _policy as model


def read_json(path: Path, *, code: str) -> dict[str, Any]:
    """Read private evidence without echoing failed JSON values."""
    try:
        value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return value
    except (ValueError, UnicodeError):
        raise model.Refusal("Malformed JSON input", code=code) from None


def source_digest() -> str:
    """Bind the admission implementation and its scan runner independently of workload code."""
    source = Path(__file__).parent
    names = (
        "__init__.py",
        "_policy.py",
        "_request.py",
        "request.schema.json",
        "_observation.py",
        "_cli.py",
        "_compat.py",
    )
    inputs = {name: (source / name).read_bytes().decode("utf-8") for name in names}
    inputs["runtime/_processes.py"] = (
        (source.parent / "runtime/_processes.py").read_bytes().decode("utf-8")
    )
    return model.digest(inputs)


def _report(text: str) -> None:
    sys.stdout.write(text + "\n")


def main(argv: list[str] | None = None) -> int:
    """Run the historical CLI and withhold private host diagnostics."""
    parser = CheckoutParser(description=__doc__)
    parser.add_argument("action", choices=("preview", "observe", "host-id"))
    parser.add_argument("--request", type=Path)
    parser.add_argument("--observation", type=Path)
    parser.add_argument("--host-id")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except model.Refusal as error:
        reason = error.code
    except (TimeoutError, subprocess.TimeoutExpired):
        reason = "observation-timeout"
    except FileNotFoundError:
        reason = "missing-prerequisite"
    except PermissionError:
        reason = "permission-denied"
    except subprocess.SubprocessError:
        reason = "measurement-failed"
    except OSError:
        reason = "host-evidence-unavailable"
    except Exception:  # noqa: BLE001  Keep unexpected private diagnostics out of receipts.
        # An unexpected defect is distinct from missing evidence. Never expose
        # exception text: it may contain private paths or subprocess arguments.
        reason = "internal-error"
    _report(
        json.dumps(
            {
                "policy": model.POLICY,
                "admitted": False,
                "liveAdmission": False,
                "installedAcceptance": False,
                "reason": reason,
            }
        )
    )
    return 1


def _run(args: argparse.Namespace) -> int:
    if args.action == "host-id":
        if not args.execute:
            raise model.Refusal("Host observation requires --execute")
        _report(json.dumps({"hostId": host_observation.host_id()}))
        return 0
    if args.request is None:
        raise model.Refusal("Explicit request required")
    request = read_json(args.request, code="invalid-request")
    model.validate(request)
    result: dict[str, Any] = {
        "sourceDigest": source_digest(),
        "policy": model.POLICY,
        "requestDigest": model.digest(request),
        "liveAdmission": False,
        "installedAcceptance": False,
    }
    if args.action == "preview":
        if args.execute:
            raise model.Refusal("Preview is offline; --execute is unsupported")
        if args.observation:
            observed = read_json(args.observation, code="invalid-observation")
            result.update(
                model.evaluate(request, observed, host_id=args.host_id or "", now=int(time.time()))
            )
    else:
        if not args.execute or not args.host_id or args.observation:
            raise model.Refusal(
                "Observe requires --execute and --host-id, without saved observations"
            )
        sample = host_observation.observe(request, expected_host_id=args.host_id)
        result.update(
            model.evaluate(
                request, sample, host_id=host_observation.host_id(), now=int(time.time())
            )
        )
        result.update(liveAdmission=True, observation=sample)
    _report(json.dumps(result, indent=2))
    return 0 if result.get("admitted", True) else 1
