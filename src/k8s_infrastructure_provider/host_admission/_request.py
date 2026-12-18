"""Decode the local request contract without remote schema resolution."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, NotRequired, TypedDict, cast

if TYPE_CHECKING:
    from jsonschema.exceptions import ValidationError


class _Account(TypedDict):
    id: str
    limitBytes: int


class _Memory(_Account):
    kind: str
    cgroup: NotRequired[str]
    cpuMillicores: NotRequired[int]


class _Disk(_Account):
    category: str
    path: str


class Request(TypedDict):
    """Describe the fields used after shape and inventory validation."""

    version: int
    target: str
    artifactDigest: str
    memory: list[_Memory]
    disk: list[_Disk]


def _message(error: ValidationError) -> str:
    path = list(error.absolute_path)
    if error.validator == "required":
        keys = cast(list[str], error.validator_value)
        obj = cast(dict[str, object], error.instance)
        path.append(next(key for key in keys if key not in obj))
    if not path:
        return "Request must be an object"
    if path == ["target"] and error.validator != "pattern":
        return "Target must be a string"
    if path[-1] == "path" and error.validator == "required":
        return "Disk account paths must be strings"
    if len(path) == 2:
        return "Resource accounts must be objects"
    return {
        "target": "Invalid request version or target",
        "version": "Invalid request version or target",
        "artifactDigest": "Immutable consumer artifact digest required",
        "memory": "Missing or oversized resource accounts",
        "disk": "Missing or oversized resource accounts",
        "id": "Invalid or duplicate account identity",
        "limitBytes": "Missing or invalid nonnegative integer metric",
        "cpuMillicores": "Missing or invalid nonnegative integer metric",
    }.get(str(path[-1]), "Account labels and paths must be strings")


try:
    SCHEMA = Path(__file__).with_name("request.schema.json").read_bytes()
except OSError:
    SCHEMA = b""


def check_shape(value: object) -> str | None:
    """Apply the bundled schema with a closed local reference registry."""
    from jsonschema import Draft202012Validator
    from referencing import Registry

    validator = Draft202012Validator(json.loads(SCHEMA), registry=Registry())
    error = next(validator.iter_errors(value), None)
    return _message(error) if error else None
