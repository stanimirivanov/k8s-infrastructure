"""Validate a reviewed kind declaration against the selected local schema."""

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, NotRequired, TypedDict, cast

if TYPE_CHECKING:
    from jsonschema.exceptions import ValidationError


class DeclarationError(ValueError):
    """Report a safe refusal without echoing the submitted values."""


def _invalid(field: str, reason: str) -> DeclarationError:
    return DeclarationError(f"Invalid declaration at {field}: {reason}.")


class _AuditPolicy(TypedDict):
    """Describe the validated fields needed for audit authorization."""

    namespace: str
    jobCreatorNamespace: str
    metadataUsers: list[str]
    delegationClosure: NotRequired[bool]


def _check_checkout_policy(declaration: dict[str, object]) -> tuple[str, str] | None:
    """Check checkout audit naming and the database exclusion."""
    cluster = cast(str, declaration["clusterName"])
    if declaration.get("metadataAudit") and not cluster.endswith("-disposable"):
        return "clusterName", "metadataAudit requires a name ending in -disposable"
    if declaration.get("databaseCapability") and cluster == "perfeng-checkout-439":
        return "clusterName", "databaseCapability requires a separate disposable cluster"
    return None


def _check_recovery_policy(declaration: dict[str, object]) -> tuple[str, str] | None:
    """Check recovery audit identities against the selected consumer."""
    audit = cast(_AuditPolicy, declaration["audit"])
    if audit.get("delegationClosure"):
        consumer = declaration["consumer"]
        workload_namespaces = {
            f"{consumer}-{suffix}" for suffix in ("apps", "data", "demo-support", "demo-operations")
        }
        if audit["namespace"] in workload_namespaces:
            return "audit.namespace", "must be separate from consumer workload namespaces"
        if audit["jobCreatorNamespace"] in workload_namespaces:
            return "audit.jobCreatorNamespace", "must be separate from consumer workload namespaces"
    reader = f"system:serviceaccount:{audit['namespace']}:neutral-reader"
    creator = f"system:serviceaccount:{audit['jobCreatorNamespace']}:neutral-creator"
    if reader not in audit["metadataUsers"]:
        return "audit.metadataUsers", "must include the audit namespace's neutral-reader"
    if creator in audit["metadataUsers"]:
        return "audit.metadataUsers", "must exclude the job creator namespace's neutral-creator"
    return None


def _refusal(error: "ValidationError") -> DeclarationError:
    field = ".".join(str(part) for part in error.absolute_path)
    if error.validator == "required":
        required = cast(list[str], error.validator_value)
        instance = cast(dict[str, object], error.instance)
        missing = next(name for name in required if name not in instance)
        return _invalid(".".join(filter(None, (field, missing))), "required field")
    messages = {
        "additionalProperties": "contains unsupported fields",
        "const": "must be true for this profile",
        "enum": "unsupported profile",
        "maximum": "above the permitted maximum",
        "minimum": "below the permitted minimum",
        "not": "reserved or forbidden value",
        "pattern": "invalid format",
        "unevaluatedProperties": "contains unsupported fields for this profile",
        "uniqueItems": "must contain distinct entries",
    }
    rule = str(error.validator)
    return _invalid(field or "$", messages.get(rule, f"violates {rule}"))


def validate_declaration(source: bytes, *, schema: Path) -> bytes:
    """Return the original bytes or raise DeclarationError before provider access."""
    try:
        from jsonschema import Draft202012Validator
        from referencing import Registry
        from referencing.exceptions import Unresolvable
    except ImportError:
        raise DeclarationError(
            "Declaration validator unavailable. Run make bootstrap in the provider checkout."
        ) from None

    try:
        declaration = json.loads(source.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise _invalid("$", "expected exactly one JSON declaration") from None
    try:
        validator = Draft202012Validator(json.loads(schema.read_bytes()), registry=Registry())
        error = next(validator.iter_errors(declaration), None)
    except (OSError, ValueError, Unresolvable):
        raise DeclarationError(
            "Registered declaration schema is unavailable or has an invalid reference."
        ) from None
    if error is not None:
        raise _refusal(error)
    match declaration["profile"]:
        case "kind-perfeng-checkout":
            refusal = _check_checkout_policy(declaration)
        case "kind-recovery-qualification":
            refusal = _check_recovery_policy(declaration)
        case _:
            refusal = None
    if refusal:
        raise _invalid(*refusal)
    return source


if __name__ == "__main__":
    try:
        sys.stdout.buffer.write(
            validate_declaration(sys.stdin.buffer.read(), schema=Path(sys.argv[1]))
        )
    except DeclarationError as exc:
        sys.exit(str(exc))
