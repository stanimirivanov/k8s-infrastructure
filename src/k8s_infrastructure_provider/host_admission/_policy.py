"""Product-neutral physical host admission; saved observations are preview evidence only."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, TypedDict, cast

from ._request import SCHEMA, Request, check_shape

GIB = 1024**3
POLICY = "physical-host-admission.v1"
CATEGORIES = {"retained": 11 * GIB, "images": 12 * GIB, "runtime": 4 * GIB, "preparation": 8 * GIB}
MAX_AGE_SECONDS = 60


class Refusal(ValueError):
    """A policy refusal with a stable, sanitized receipt category."""

    def __init__(self, message: str, *, code: str = "invalid-request") -> None:
        """Keep private evidence out of the public reason."""
        super().__init__(message)
        self.code = code


def digest(value: object) -> str:
    """Identify canonical request, boot and physical account data."""
    return (
        "sha256:"
        + hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()
    )


def integer(value: object, *, code: str = "invalid-request") -> int:
    """Accept only exact unsigned values within the signed 64-bit range."""
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise Refusal("Missing or invalid nonnegative integer metric", code=code)
    return value


def validate(request: object) -> None:
    """Require explicit consumer bounds before any host interaction."""
    validated(request)


def validated(value: object) -> Request:
    """Narrow untrusted input only after the schema and physical inventory agree."""
    request = _shape(value)
    for accounts in (request["memory"], request["disk"]):
        if len({item["id"] for item in accounts}) != len(accounts):
            raise Refusal("Invalid or duplicate account identity")
        for item in accounts:
            integer(item["limitBytes"])
    kinds = {item.get("kind") for item in request["memory"]}
    if kinds != {"workload", "browser", "tooling"}:
        raise Refusal("Explicit workload, browser and tooling accounts required")
    tools = [item for item in request["memory"] if item["kind"] == "tooling"]
    if (
        sum(item["limitBytes"] for item in tools) > 2 * GIB
        or sum(integer(item["cpuMillicores"]) for item in tools) > 1000
    ):
        raise Refusal("Aggregate host tooling exceeds one CPU or 2GiB")
    if {item.get("category") for item in request["disk"]} != set(CATEGORIES):
        raise Refusal("All four physical disk categories required")
    return request


class _Filesystem(TypedDict):
    filesystemId: str
    incrementalBytes: int
    remainingBytes: int


class Decision(TypedDict):
    """Describe a capacity decision without granting installation authority."""

    policy: str
    requestDigest: str
    artifactDigest: str
    target: str
    hostId: str
    observedAt: int
    admitted: bool
    memoryIncrementalBytes: int
    memoryRemainingBytes: int
    filesystems: list[_Filesystem]
    reasons: list[str]
    installedAcceptance: bool


@dataclass
class _Store:
    available: int
    incremental: int = 0


def _evidence(request: Request, observation: object, host_id: str, now: int) -> dict[str, Any]:
    if not isinstance(observation, dict):
        raise Refusal("Observation must be an object", code="invalid-observation")
    for field in ("memory", "disk"):
        metrics = observation.get(field)
        if not isinstance(metrics, dict) or any(
            not isinstance(metric, dict) for metric in metrics.values()
        ):
            raise Refusal("Observation accounts must be objects", code="invalid-observation")
    if (
        type(observation.get("version")) is not int
        or observation.get("version") != 1
        or observation.get("requestDigest") != digest(request)
        or observation.get("target") != request["target"]
        or not host_id
        or observation.get("hostId") != host_id
    ):
        raise Refusal("Stale request, target or host identity", code="identity-mismatch")
    age = integer(now, code="invalid-observation") - integer(
        observation.get("observedAt"), code="invalid-observation"
    )
    if not 0 <= age <= MAX_AGE_SECONDS:
        raise Refusal("Stale or future observation; observe again", code="stale-observation")
    for field, accounts in (("memory", request["memory"]), ("disk", request["disk"])):
        if set(observation[field]) != {item["id"] for item in accounts}:
            raise Refusal(
                "Observation account inventory differs from request", code="invalid-observation"
            )
    return observation


def _memory(request: Request, observation: dict[str, Any]) -> int:
    incremental_memory = 0
    for item in request["memory"]:
        resident = integer(
            observation["memory"][item["id"]].get("residentBytes"), code="invalid-observation"
        )
        if resident > item["limitBytes"]:
            raise Refusal("Resident memory exceeds declared bound", code="resource-bound-exceeded")
        incremental_memory += item["limitBytes"] - resident
    return incremental_memory


def _disk(request: Request, observation: dict[str, Any]) -> list[_Filesystem]:
    stores: dict[str, _Store] = {}
    physical: dict[str, tuple[str, str, int, int]] = {}
    categories = dict.fromkeys(CATEGORIES, 0)
    for item in request["disk"]:
        metric = observation["disk"][item["id"]]
        filesystem, account = metric.get("filesystemId"), metric.get("physicalId")
        if (
            not isinstance(filesystem, str)
            or not filesystem
            or not isinstance(account, str)
            or not account
        ):
            raise Refusal(
                "Missing physical filesystem/account identity", code="invalid-observation"
            )
        available, resident = (
            integer(metric.get("availableBytes"), code="invalid-observation"),
            integer(metric.get("residentBytes"), code="invalid-observation"),
        )
        if resident > item["limitBytes"]:
            raise Refusal("Resident disk exceeds declared bound", code="resource-bound-exceeded")
        signature = (filesystem, item["category"], item["limitBytes"], resident)
        if account in physical and physical[account] != signature:
            raise Refusal("Conflicting aliases for physical account", code="invalid-observation")
        store = stores.setdefault(filesystem, _Store(available))
        if store.available != available:
            raise Refusal("Conflicting shared filesystem observations", code="invalid-observation")
        if account not in physical:
            physical[account] = signature
            categories[item["category"]] += item["limitBytes"]
            store.incremental += item["limitBytes"] - resident
    if any(categories[key] > bound for key, bound in CATEGORIES.items()):
        raise Refusal(
            "Physical disk category exceeds approved envelope", code="resource-bound-exceeded"
        )
    return [
        {
            "filesystemId": key,
            "incrementalBytes": value.incremental,
            "remainingBytes": value.available - value.incremental,
        }
        for key, value in sorted(stores.items())
    ]


def evaluate(request: object, observation: object, *, host_id: str, now: int) -> Decision:
    """Account physical growth from supplied evidence without observing the host."""
    selected = validated(request)
    observed = _evidence(selected, observation, host_id, now)
    incremental_memory = _memory(selected, observed)
    remaining_memory = (
        integer(observed.get("memAvailableBytes"), code="invalid-observation") - incremental_memory
    )
    filesystems = _disk(selected, observed)
    reasons = []
    if remaining_memory < 4 * GIB:
        reasons.append("insufficient-memory")
    if any(item["remainingBytes"] < 10 * GIB for item in filesystems):
        reasons.append("insufficient-disk")
    return {
        "policy": POLICY,
        "requestDigest": digest(request),
        "artifactDigest": selected["artifactDigest"],
        "target": selected["target"],
        "hostId": host_id,
        "observedAt": observed["observedAt"],
        "admitted": not reasons,
        "memoryIncrementalBytes": incremental_memory,
        "memoryRemainingBytes": remaining_memory,
        "filesystems": filesystems,
        "reasons": reasons,
        "installedAcceptance": False,
    }


def _shape(value: object) -> Request:
    try:
        if not SCHEMA:
            raise FileNotFoundError
        reason = check_shape(value)
    except (ImportError, FileNotFoundError, json.JSONDecodeError):
        raise Refusal(
            "Host admission schema unavailable. Run make bootstrap.", code="missing-prerequisite"
        ) from None
    if reason:
        raise Refusal(reason)
    request = cast(Request, value)
    # JSON Schema treats 1.0 as integral. Admission requires exact Python integers.
    if type(request["version"]) is not int:
        raise Refusal("Invalid request version or target")
    return request
