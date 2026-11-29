"""Dispatch checks and report required evidence that could not run."""

import subprocess
import sys
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from typing import Any, TextIO

from .manifest import inventory_errors, pairing_errors
from .native import DIAGNOSTIC_LIMIT, run_tool


def manifest_errors(root: Path, manifest: dict[str, Any]) -> list[str]:
    """Find invalid registry references and inventory entries."""
    return pairing_errors(root, manifest["checks"], manifest["compatibility"]) + inventory_errors(
        manifest.get("inventory")
    )


def _report(check_id: str, check: dict[str, Any], path: str, reason: str) -> None:
    print(f"{check_id}: {path}: {reason}", file=sys.stderr)
    if fix := check.get("fix"):
        print(f"  Fix: {fix}", file=sys.stderr)
    print(f"  Guide: {check.get('guide', '-')}", file=sys.stderr)
    print(f"  Remediation: {check.get('remediation', '-')}", file=sys.stderr)


def _write_diagnostics(output: bytes, stream: TextIO) -> None:
    stream.write(output[:DIAGNOSTIC_LIMIT].decode("utf-8", errors="replace"))
    if len(output) > DIAGNOSTIC_LIMIT:
        stream.write("\n[Native diagnostic output truncated.]\n")
    stream.flush()


def _run_native(
    root: Path, check_id: str, check: dict[str, Any], args: list[str], *, timeout: int
) -> int:
    path = check.get("path", ".")
    try:
        result = run_tool([sys.executable, *args], root, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        _write_diagnostics(error.output or b"", sys.stdout)
        _write_diagnostics(error.stderr or b"", sys.stderr)
        _report(check_id, check, path, f"incomplete: {args[1]} timed out after {timeout}s")
        return 2
    except OSError as error:
        _report(check_id, check, path, f"incomplete: cannot run {args[1]}: {error}")
        return 2
    _write_diagnostics(result.stdout, sys.stdout)
    _write_diagnostics(result.stderr, sys.stderr)
    status = result.returncode
    if status:
        _report(check_id, check, path, f"{args[1]} exited with status {status}")
    return status if status >= 0 else 128 - status


def run_check(
    root: Path, manifest: dict[str, Any], check_id: str, *, pr_event: bool = False
) -> int:
    """Run one check with native diagnostics and exit status.

    Report unavailable required evidence as incomplete with status 2.
    """
    check = manifest["checks"][check_id]
    dispatch = check["dispatch"]
    if dispatch == "harness.sprawl":
        from .sprawl import InventoryUnavailable, inventory_findings

        errors = inventory_errors(manifest.get("inventory"))
        if errors:
            for error in errors:
                _report(check_id, check, "harness/manifest.toml", error)
            return 1
        try:
            findings = inventory_findings(root, manifest["inventory"], manifest["compatibility"])
        except InventoryUnavailable as error:
            _report(check_id, check, ".", f"incomplete: {error}. {check['prerequisites']}")
            return 2
        for path, reason in findings:
            _report(check_id, check, path, reason)
        if findings:
            return 1
        print("Script-sprawl inventory matches the checkout.")
        return 0

    if dispatch == "ruff-check":
        if find_spec("ruff") is None:
            _report(check_id, check, "pyproject.toml", "incomplete: Ruff is unavailable")
            return 2
        return _run_native(
            root, check_id, check, ["-m", "ruff", "check", "--no-cache", "."], timeout=30
        )
    elif dispatch == "manifest-lint":
        errors = manifest_errors(root, manifest)
        for error in errors:
            _report(check_id, check, "harness/manifest.toml", error)
        return int(bool(errors))
    elif dispatch == "focused-unittest":
        return _run_native(
            root,
            check_id,
            check,
            [
                "-m",
                "unittest",
                "-v",
                "harness.tests.test_check_docs",
                "harness.tests.test_repository_policy",
            ],
            timeout=60,
        )
    else:
        command = import_module(dispatch).main
        if dispatch == "harness.repository_policy":
            status = command(["--pr-event"] if pr_event else [])
        else:
            status = command()
    if status:
        _report(check_id, check, check.get("path", "."), check["description"])
    return status
