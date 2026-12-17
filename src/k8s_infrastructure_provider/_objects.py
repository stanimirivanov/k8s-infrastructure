"""Compare and identify Kubernetes objects without cluster access."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any, cast


def fingerprint(item: Mapping[str, Any]) -> str:
    """Hash the desired API schema with Kubernetes defaults."""
    value = (
        dict(item.get("spec", {}))
        if item["kind"] == "CustomResourceDefinition"
        else {
            key: item.get(key)
            for key in ("value", "globalDefault", "description", "preemptionPolicy")
        }
    )
    if item["kind"] == "CustomResourceDefinition":
        value.setdefault("preserveUnknownFields", False)
        value.setdefault("conversion", {"strategy": "None"})
    else:
        value["globalDefault"] = value["globalDefault"] or False
        value["preemptionPolicy"] = value["preemptionPolicy"] or "PreemptLowerPriority"
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def contains(expected: object, actual: object) -> bool:
    """Match expected fields, allowing omitted empty lists."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            (key in actual and contains(value, actual[key]))
            or (key not in actual and isinstance(value, list) and not value)
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(expected) == len(actual)
            and all(contains(a, b) for a, b in zip(expected, actual, strict=True))
        )
    return expected == actual


def reference(item: Mapping[str, Any]) -> tuple[str, str, str | None]:
    """Return the object kind, name, and namespace if present."""
    metadata = item["metadata"]
    return (
        cast(str, item["kind"]),
        cast(str, metadata["name"]),
        cast(str | None, metadata.get("namespace")),
    )
