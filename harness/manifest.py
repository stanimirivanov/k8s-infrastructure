"""Validate the harness registry and its documentation references."""

import re
from pathlib import Path
from typing import Any

# Local deadlines are independent of hosted setup and diagnostic time.
WATCHDOG_SECONDS = {"kind-plan": 300, "supply-chain": 600, "workflows-asset": 600}

CHECK_DISPATCHES = {
    "fast-lint": "ruff-check",
    "focused-tests": "focused-unittest",
    "kind-plan": "make-kind-plan-check",
    "manifest-lint": "manifest-lint",
    "markdown-links": "harness.check_docs",
    "model-review": "harness.model_review",
    "pr-quality": "make-verify",
    "provider-independence": "harness.provider_independence",
    "repository-policy": "harness.repository_policy",
    "script-sprawl": "harness.sprawl",
    "supply-chain": "make-supply-chain",
    "workflows-asset": "make-workflows-asset-check",
}
REQUIRED_COMPATIBILITY = {
    "scripts/check_docs.py": "markdown-links",
    "scripts/repository_policy.py": "repository-policy",
}
EDIT_CHECKS = ("fast-lint", "script-sprawl")
MANUAL_STAGE_CHECKS = {
    "edit": EDIT_CHECKS,
    "commit": (
        *EDIT_CHECKS,
        "manifest-lint",
        "markdown-links",
        "repository-policy",
        "focused-tests",
    ),
}
STAGE_CHECKS = {
    **MANUAL_STAGE_CHECKS,
    "drift": ("markdown-links", "repository-policy", "supply-chain"),
}
KNOWN_STAGES = (*STAGE_CHECKS, "pr", "pr-metadata", "advisory")


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _string_list(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(_nonempty(item) for item in value)


def check_metadata_errors(checks: object) -> list[str]:
    """Return diagnostics for invalid check metadata.

    Accept an unchecked value from the TOML parser. Validate this value
    before checking adapter declarations or file references.
    """
    if not isinstance(checks, dict) or not checks:
        return ["checks: expected a nonempty table of checks"]
    errors = []
    blocking_checks: dict[str, set[str]] = {stage: set() for stage in KNOWN_STAGES}
    for check_id, check in checks.items():
        if not isinstance(check, dict):
            errors.append(f"{check_id}: expected a table")
            continue
        for field in ("description", "category", "prerequisites"):
            if not _nonempty(check.get(field)):
                errors.append(f"{check_id}: {field}: expected a nonempty string")
        stages = check.get("stages")
        if not _string_list(stages):
            errors.append(f"{check_id}: stages: expected a nonempty list of stage names")
        else:
            for stage in stages:
                if stage not in KNOWN_STAGES:
                    errors.append(f"{check_id}: stages: unknown stage {stage!r}")
                elif check.get("blocking") is True:
                    blocking_checks[stage].add(check_id)
        dispatch = check.get("dispatch")
        expected_dispatch = CHECK_DISPATCHES.get(check_id)
        if expected_dispatch is not None and dispatch != expected_dispatch:
            errors.append(f"{check_id}: dispatch: expected {expected_dispatch!r}")
        elif dispatch not in CHECK_DISPATCHES.values():
            errors.append(f"{check_id}: dispatch: expected a supported harness check")
        if not isinstance(check.get("blocking"), bool):
            errors.append(f"{check_id}: blocking: expected a boolean")
    for stage, required in STAGE_CHECKS.items():
        for check_id in required:
            if check_id not in blocking_checks[stage]:
                errors.append(f"{stage}: required blocking check {check_id!r} is missing")
    return errors


def compatibility_errors(checks: dict[str, dict[str, Any]], compatibility: object) -> list[str]:
    """Check legacy adapter declarations without reading files.

    Pass validated check metadata and the unchecked compatibility
    table. Return diagnostics for missing or invalid declarations.
    """
    if not isinstance(compatibility, dict):
        return ["compatibility: expected a table of legacy entry points"]

    errors = []
    for path, check_id in REQUIRED_COMPATIBILITY.items():
        if path not in compatibility:
            errors.append(f"{path}: compatibility: expected an adapter for {check_id!r}")
    for path, adapter in compatibility.items():
        if not isinstance(adapter, dict):
            errors.append(f"{path}: compatibility: expected a table")
            continue
        check_id = adapter.get("check")
        required_check = REQUIRED_COMPATIBILITY.get(path)
        if required_check is not None and check_id != required_check:
            errors.append(f"{path}: compatibility: expected an adapter for {required_check!r}")
        elif not isinstance(check_id, str) or check_id not in checks:
            errors.append(f"{path}: compatibility: unknown check {check_id!r}")
        if not _string_list(adapter.get("commands")):
            errors.append(f"{path}: compatibility: expected a nonempty list of commands")
    return errors


def inventory_errors(inventory: object) -> list[str]:
    """Report invalid inventory metadata before scanning files."""
    if not isinstance(inventory, dict):
        return ["inventory: expected a table"]
    errors = []
    for section in ("routes", "shell", "runbook", "generated"):
        records = inventory.get(section)
        if not isinstance(records, dict):
            errors.append(f"inventory.{section}: expected a table")
            continue
        for path, value in records.items():
            if not _nonempty(value):
                errors.append(f"inventory.{section}: {path}: expected a nonempty string")
            elif section in {"runbook", "generated"} and not re.fullmatch(r"[a-f0-9]{64}", value):
                errors.append(f"inventory.{section}: {path}: expected a SHA-256 fingerprint")
    for section in ("python", "executable", "make", "just", "ci"):
        entries = inventory.get(section)
        if not isinstance(entries, dict):
            errors.append(f"inventory.{section}: expected a table")
            continue
        for path, entry in entries.items():
            label = f"inventory.{section}: {path}"
            if section in {"python", "executable"}:
                if not _nonempty(entry):
                    errors.append(f"{label}: expected an ownership category")
                continue
            if not isinstance(entry, dict):
                errors.append(f"{label}: expected a table of individual entries")
                continue
            for name, details in entry.items():
                if section != "ci":
                    if not _nonempty(details):
                        errors.append(f"{label}: {name}: expected an ownership category")
                    continue
                if not isinstance(details, dict):
                    errors.append(f"{label}: {name}: expected a table for the step")
                    continue
                if details.get("kind") not in ("declarative", "harness", "setup", "operational"):
                    errors.append(f"{label}: {name}: invalid step kind")
                if not _nonempty(details.get("command")):
                    errors.append(f"{label}: {name}: expected a command")
                fingerprint = details.get("sha256")
                if not isinstance(fingerprint, str) or not re.fullmatch(
                    r"[a-f0-9]{64}", fingerprint
                ):
                    errors.append(f"{label}: {name}: expected a lowercase SHA-256 fingerprint")
    return errors


def _reference_error(root: Path, reference: object) -> str | None:
    if not isinstance(reference, str) or not reference.strip():
        return "missing reference"
    name, separator, anchor = reference.partition("#")
    try:
        path = (root / name).resolve()
        if Path(name).is_absolute() or not path.is_relative_to(root):
            return f"expected a repository-relative path in {reference!r}"
        if not path.is_file():
            return f"missing file {name!r}"
    except (OSError, RuntimeError, ValueError) as error:
        return f"invalid path {name!r}: {error}"
    if separator:
        from .check_docs import heading_anchors

        try:
            anchors = heading_anchors(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError) as error:
            return f"cannot read {name!r}: {error}"
        if anchor not in anchors:
            return f"missing heading in {reference!r}"
    return None


def pairing_errors(
    root: Path, checks: dict[str, dict[str, Any]], compatibility: dict[str, dict[str, Any]]
) -> list[str]:
    """Check local guide, remediation, and adapter references.

    Each check requires a guide. A blocking check also requires a
    remediation reference.

    Args:
        root: Resolved checkout directory.
        checks: Validated check metadata keyed by check ID.
        compatibility: Validated adapter declarations.

    Returns:
        Diagnostics for missing references or unresolved paths and
        headings. An empty result means all references resolve.
    """
    errors = []
    for check_id, check in checks.items():
        fields = ["guide"]
        if check["blocking"] or "remediation" in check:
            fields.append("remediation")
        for field in fields:
            if error := _reference_error(root, check.get(field)):
                errors.append(f"{check_id}: {field}: {error}")

    for path in compatibility:
        if error := _reference_error(root, path):
            errors.append(f"{path!r}: compatibility: {error}")
    return errors
