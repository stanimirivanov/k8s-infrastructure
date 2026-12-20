"""Dispatch checks and report required evidence that could not run."""

import os
import re
import shutil
import subprocess
import sys
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from .manifest import inventory_errors, pairing_errors
from .native import DIAGNOSTIC_LIMIT, run_tool, write_diagnostics

# The full verbose unittest suite exceeds the per-tool diagnostic limit.
_PR_QUALITY_DIAGNOSTIC_LIMIT = 512 * 1024

# Match uv 0.12.5 fetch errors for the default advisory endpoints.
_OSV_ADVISORY_URL = rb"https://api\.osv\.dev/v1/(?:querybatch|vulns/[\w.-]+)"
_OSV_UNAVAILABLE_DIAGNOSTICS = (
    re.compile(
        rb"error: Network connectivity is disabled, but the requested data wasn't "
        rb"found in the cache for: `" + _OSV_ADVISORY_URL + rb"`"
    ),
    re.compile(
        rb"error: (?:error sending request|error decoding response body|"
        rb"HTTP status (?:client error \(4\d{2}|server error \(5\d{2})(?: [^)]+)?\))"
        rb" for url \(" + _OSV_ADVISORY_URL + rb"\)"
    ),
)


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


def _run_native(
    root: Path,
    check_id: str,
    check: dict[str, Any],
    command: list[str],
    *,
    tool: str,
    timeout: int,
    diagnostic_limit: int = DIAGNOSTIC_LIMIT,
    distinguish_incomplete: bool = False,
) -> int:
    path = check.get("path", ".")
    pr_quality = check_id == "pr-quality"
    forward_on_cancel = check_id in {"kind-plan", "supply-chain", "workflows-asset"}

    def forward_diagnostics(stdout: bytes, stderr: bytes) -> None:
        write_diagnostics(stdout, sys.stdout, limit=diagnostic_limit)
        write_diagnostics(stderr, sys.stderr, limit=diagnostic_limit)

    try:
        result = run_tool(
            command,
            root,
            timeout=timeout,
            stdout_limit=diagnostic_limit,
            stderr_limit=diagnostic_limit,
            cancel_on_sigterm=pr_quality or forward_on_cancel,
            on_cancel=forward_diagnostics if forward_on_cancel else None,
        )
    except subprocess.TimeoutExpired as error:
        forward_diagnostics(error.output or b"", error.stderr or b"")
        _report(check_id, check, path, f"incomplete: {tool} timed out after {timeout}s")
        return 2
    except OSError as error:
        _report(check_id, check, path, f"incomplete: cannot run {tool}: {error}")
        return 2
    forward_diagnostics(result.stdout, result.stderr)
    status = result.returncode
    if status:
        incomplete = False
        reason = f"{tool} exited with status {status}"
        if check_id in {"pr-quality", "workflows-asset"} and shutil.which("helm") is None:
            print(
                f"{check_id}: {path}: incomplete: Helm v4.1.4 is unavailable on PATH",
                file=sys.stderr,
            )
        elif check_id == "kind-plan" and not os.environ.get("KIND_TEST_JUST"):
            print(
                f"{check_id}: {path}: incomplete: KIND_TEST_JUST is unset or empty",
                file=sys.stderr,
            )
        if check_id in {"supply-chain", "workflows-asset"} and shutil.which("uv") is None:
            print(f"{check_id}: {path}: incomplete: uv is unavailable on PATH", file=sys.stderr)
            incomplete = True
        elif check_id == "supply-chain" and any(
            diagnostic.fullmatch(line)
            for line in result.stderr.splitlines()
            for diagnostic in _OSV_UNAVAILABLE_DIAGNOSTICS
        ):
            reason = f"incomplete: OSV advisory data unavailable ({reason})"
            incomplete = True
        elif distinguish_incomplete and status < 0:
            reason = f"incomplete: {tool} stopped by signal {-status}"
            incomplete = True
        _report(check_id, check, path, reason)
        if distinguish_incomplete:
            return 2 if incomplete else 1
    return status if status >= 0 else 128 - status


def run_check(
    root: Path,
    manifest: dict[str, Any],
    check_id: str,
    *,
    pr_event: bool = False,
    distinguish_incomplete: bool = False,
) -> int:
    """Run one check with native diagnostics and exit status.

    Report unavailable required evidence as incomplete. With
    distinguish_incomplete, reserve status 2 for incomplete evidence
    and return 1 for a completed check reporting findings.
    """
    check = manifest["checks"][check_id]
    dispatch = check["dispatch"]
    if dispatch == "harness.provider_independence":
        from .provider_independence import verify

        status = verify(root, manifest["compatibility"].keys())
        if status:
            _report(check_id, check, "scripts/ and tests/", check["description"])
        return status
    if dispatch == "harness.sprawl":
        from .sprawl import InventoryUnavailable, inventory_findings

        errors = inventory_errors(manifest.get("inventory"))
        if errors:
            for error in errors:
                _report(check_id, check, "harness/manifest.toml", error)
            return 1
        try:
            findings, summary = inventory_findings(
                root, manifest["inventory"], manifest["compatibility"]
            )
            print(summary)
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
            root,
            check_id,
            check,
            [sys.executable, "-m", "ruff", "check", "--no-cache", "."],
            tool="ruff",
            timeout=30,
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
                sys.executable,
                "-m",
                "unittest",
                "-v",
                "harness.tests.test_check_docs",
                "harness.tests.test_repository_policy",
            ],
            tool="unittest",
            timeout=60,
        )
    elif dispatch == "make-verify":
        return _run_native(
            root,
            check_id,
            check,
            ["make", "verify"],
            tool="make verify",
            # One deadline covers both coverage runs and the editable and wheel replays.
            timeout=20 * 60,
            diagnostic_limit=_PR_QUALITY_DIAGNOSTIC_LIMIT,
        )
    elif dispatch == "make-kind-plan-check":
        return _run_native(
            root,
            check_id,
            check,
            ["make", "kind-plan-check"],
            tool="make kind-plan-check",
            timeout=300,
        )
    elif dispatch == "make-supply-chain":
        return _run_native(
            root,
            check_id,
            check,
            ["make", "supply-chain"],
            tool="make supply-chain",
            timeout=600,
            distinguish_incomplete=distinguish_incomplete,
        )
    elif dispatch == "make-workflows-asset-check":
        return _run_native(
            root,
            check_id,
            check,
            ["make", "workflows-asset-check"],
            tool="make workflows-asset-check",
            timeout=600,
        )
    else:
        command = import_module(dispatch).main
        try:
            if dispatch == "harness.repository_policy":
                status = command(["--pr-event"] if pr_event else [])
            else:
                status = command()
        except (OSError, UnicodeError) as error:
            if not distinguish_incomplete:
                raise
            _report(check_id, check, check.get("path", "."), f"incomplete: {error}")
            return 2
    if status:
        _report(check_id, check, check.get("path", "."), check["description"])
    return status
