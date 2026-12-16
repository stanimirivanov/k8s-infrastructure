"""Validate a reviewed kind declaration for the Bash launcher."""

import json
import sys
from pathlib import Path
from typing import NotRequired, TypedDict, cast

SCHEMA = Path(__file__).resolve().parents[1] / "declaration-v1.schema.json"


class AuditPolicy(TypedDict):
    """Describe the validated fields needed for audit authorization."""

    namespace: str
    jobCreatorNamespace: str
    metadataUsers: list[str]
    delegationClosure: NotRequired[bool]


def check_checkout_policy(declaration: dict[str, object]) -> tuple[str, str] | None:
    """Check checkout audit naming and the database exclusion."""
    cluster = cast(str, declaration["clusterName"])
    if declaration.get("metadataAudit") and not cluster.endswith("-disposable"):
        return "clusterName", "metadataAudit requires a name ending in -disposable"
    if declaration.get("databaseCapability") and cluster == "perfeng-checkout-439":
        return "clusterName", "databaseCapability requires a separate disposable cluster"
    return None


def check_recovery_policy(declaration: dict[str, object]) -> tuple[str, str] | None:
    """Check recovery audit identities against the selected consumer."""
    audit = cast(AuditPolicy, declaration["audit"])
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


def main() -> int:
    """Pass validated declaration bytes through to the launcher."""
    try:
        from jsonschema import Draft202012Validator
        from referencing import Registry
        from referencing.exceptions import Unresolvable
    except ImportError:
        print(
            "Declaration validator unavailable. Run make bootstrap in the provider checkout.",
            file=sys.stderr,
        )
        return 1

    source = sys.stdin.buffer.read()
    try:
        declaration = json.loads(source.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return refuse("$", "expected exactly one JSON declaration")
    try:
        schema = json.loads(SCHEMA.read_bytes())
        validator = Draft202012Validator(schema, registry=Registry())
        error = next(iter(validator.iter_errors(declaration)), None)
    except (OSError, ValueError, Unresolvable):
        print(
            "Registered declaration schema is unavailable or has an invalid reference.",
            file=sys.stderr,
        )
        return 1
    if error is not None:
        field = ".".join(str(part) for part in error.absolute_path)
        if error.validator == "required":
            missing = next(name for name in error.validator_value if name not in error.instance)
            return refuse(".".join(filter(None, (field, missing))), "required field")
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
        return refuse(field or "$", messages.get(error.validator, f"violates {error.validator}"))
    status = authorize(declaration)
    if status == 0:
        sys.stdout.buffer.write(source)
    return status


def authorize(declaration: dict[str, object]) -> int:
    """Check relationships between validated declaration fields."""
    match declaration["profile"]:
        case "kind-perfeng-checkout":
            error = check_checkout_policy(declaration)
        case "kind-recovery-qualification":
            error = check_recovery_policy(declaration)
        case _:
            error = None
    return refuse(*error) if error else 0


def refuse(field: str, reason: str) -> int:
    """Report a refusal without showing the declaration value."""
    print(f"Invalid declaration at {field}: {reason}.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
