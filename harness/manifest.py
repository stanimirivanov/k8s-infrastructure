"""Validate the harness registry and its documentation references."""

from pathlib import Path
from typing import Any

CHECK_MODULES = ("harness.check_docs", "harness.repository_policy")


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _string_list(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(_nonempty(item) for item in value)


def check_metadata_errors(checks: object) -> list[str]:
    """Report malformed check entries before describing or dispatching them."""
    if not isinstance(checks, dict) or not checks:
        return ["checks: expected a nonempty table of checks"]
    errors = []
    for check_id, check in checks.items():
        if not isinstance(check, dict):
            errors.append(f"{check_id}: expected a table")
            continue
        for field in ("description", "category", "prerequisites"):
            if not _nonempty(check.get(field)):
                errors.append(f"{check_id}: {field}: expected a nonempty string")
        if not _string_list(check.get("stages")):
            errors.append(f"{check_id}: stages: expected a nonempty list of stage names")
        if check.get("dispatch") not in CHECK_MODULES:
            errors.append(f"{check_id}: dispatch: expected a supported harness check module")
        if not isinstance(check.get("blocking"), bool):
            errors.append(f"{check_id}: blocking: expected a boolean")
    return errors


def _reference_error(root: Path, reference: object) -> str | None:
    if not isinstance(reference, str) or not reference.strip():
        return "missing reference"
    name, separator, anchor = reference.partition("#")
    path = (root / name).resolve()
    if Path(name).is_absolute() or not path.is_relative_to(root):
        return f"expected a repository-relative path in {reference!r}"
    if not path.is_file():
        return f"missing file {name!r}"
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
    root: Path, checks: dict[str, dict[str, Any]], compatibility: object
) -> list[str]:
    """Report broken check-to-guide, remediation, and compatibility references."""
    errors = []
    for check_id, check in checks.items():
        fields = ["guide"]
        if check["blocking"] or "remediation" in check:
            fields.append("remediation")
        for field in fields:
            if error := _reference_error(root, check.get(field)):
                errors.append(f"{check_id}: {field}: {error}")

    if not isinstance(compatibility, dict):
        return [*errors, "compatibility: expected a table of legacy entry points"]
    for path, adapter in compatibility.items():
        if error := _reference_error(root, path):
            errors.append(f"{path}: compatibility: {error}")
        if not isinstance(adapter, dict):
            errors.append(f"{path}: compatibility: expected a table")
            continue
        check_id = adapter.get("check")
        if not isinstance(check_id, str) or check_id not in checks:
            errors.append(f"{path}: compatibility: unknown check {check_id!r}")
        if not _string_list(adapter.get("commands")):
            errors.append(f"{path}: compatibility: expected a nonempty list of commands")
    return errors
