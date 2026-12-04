"""Prove expired delegation outcomes from a single native API audit stream."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from .....local_kind import CommandFailure
from ... import registered_audit as audit
from ...kubernetes import kube
from ...profile import RegisteredKindTarget
from . import launch_gate
from .policy import (
    CUTOFF_DENIAL,
    RESERVATION_DENIAL,
    Operation,
    namespaces,
    operations_namespace,
    username,
)

FAILURE_ANNOTATION = "validation.policy.admission.k8s.io/validation_failure"
AUTHORIZATION = "authorization.k8s.io/decision"
CLOSED_REASON = "closed-without-accepted-job"
WITHDRAWAL_VERSION = 2


@dataclass(frozen=True)
class Disposition:
    """Describe native acceptance and whether the interval excludes another Job."""

    interval: dict
    accepted: tuple[str, ...]
    inconclusive: bool


def _sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _uri(operation: Operation) -> str:
    return f"/apis/batch/v1/namespaces/{operation.namespace}/jobs"


def _launcher(target: RegisteredKindTarget, operation: Operation) -> str:
    return username(operations_namespace(target), operation.launcher)


def _policy(target: RegisteredKindTarget, operation: Operation, suffix: str) -> str:
    return f"{target.consumer}-{operation.launcher}-job{suffix}"


def _effective(event: dict) -> str:
    return event.get("impersonatedUser", event["user"])["username"]


def _rejected(event: dict, policy: str | None = None, message: str | None = None) -> bool:
    status = event["responseStatus"]
    if (status["code"], status.get("reason")) not in {(403, "Forbidden"), (422, "Invalid")}:
        return False
    annotations = event.get("annotations", {})
    failures = json.loads(annotations.get(FAILURE_ANNOTATION, "[]"))
    return any(
        item["policy"] == item["binding"]
        and (policy is None or item["policy"] == policy)
        and {"Deny", "Audit"} <= set(item["validationActions"])
        and (message is None or item["message"] == message)
        and any(
            cause.get("message", "").startswith(
                f"ValidatingAdmissionPolicy '{item['policy']}' with binding '{item['binding']}' denied request: "
            )
            for cause in status.get("details", {}).get("causes", [])
        )
        for item in failures
    )


def _read_events(data: bytes, operation: Operation) -> dict[str, dict[str, tuple[int, dict]]]:
    if not data or not data.endswith(b"\n"):
        raise ValueError("Native delegation audit has an incomplete record boundary")
    uri = _uri(operation)
    events: dict[str, dict[str, tuple[int, dict]]] = {}
    offset = 0
    for row in data.splitlines(keepends=True):
        offset += len(row)
        event = json.loads(row)
        if event["apiVersion"] != "audit.k8s.io/v1" or event["kind"] != "Event":
            raise ValueError("Invalid native audit Event")
        parsed = urlsplit(event["requestURI"])
        ref = event.get("objectRef") or {}
        potentially_relevant = event["verb"] in {"create", "patch"} and (
            (ref.get("apiGroup"), ref.get("resource"), ref.get("namespace"))
            == ("batch", "jobs", operation.namespace)
            and not ref.get("subresource")
            or parsed.path == uri
            or parsed.path == f"{uri}/{operation.name}"
        )
        if not potentially_relevant:
            continue
        if (
            parsed.scheme
            or parsed.netloc
            or parsed.fragment
            or event["level"] != "RequestResponse"
            or not audit._is_uid(event["auditID"])
            or not event["user"]["username"]
            or event["stage"] not in {"RequestReceived", "ResponseComplete", "Panic"}
            or _event_time(event, "stageTimestamp") < _event_time(event, "requestReceivedTimestamp")
            or (
                ref.get("apiGroup"),
                ref.get("apiVersion"),
                ref.get("resource"),
                ref.get("namespace"),
            )
            != ("batch", "v1", "jobs", operation.namespace)
        ):
            raise ValueError("Invalid native delegation audit request identity")
        if event["verb"] == "patch":
            name = ref["name"]
            if parsed.path != f"{uri}/{name}":
                raise ValueError("Native Job PATCH has conflicting name")
            if name != operation.name:
                continue
        elif parsed.path != uri:
            raise ValueError("Native Job POST has conflicting scope")
        stages = events.setdefault(event["auditID"], {})
        if event["stage"] in stages:
            raise ValueError("Native delegation audit has duplicate request stages")
        stages[event["stage"]] = (offset, event)
    return events


def _event_time(event: dict, key: str) -> datetime:
    return audit._timestamp(event[key])


def _completed(stages: dict[str, tuple[int, dict]]) -> dict | None:
    if stages.keys() != {"RequestReceived", "ResponseComplete"}:
        return None
    start_offset, start = stages["RequestReceived"]
    end_offset, end = stages["ResponseComplete"]
    fields = ("user", "verb", "requestURI", "level", "requestReceivedTimestamp")
    if (
        start_offset >= end_offset
        or any(start.get(key) != end.get(key) for key in fields)
        or _event_time(start, "stageTimestamp") > _event_time(end, "stageTimestamp")
        or start.get("impersonatedUser")
    ):
        raise ValueError("Native delegation audit request stages disagree")
    return end


def _query(event: dict) -> dict[str, list[str]]:
    return parse_qs(urlsplit(event["requestURI"]).query, keep_blank_values=True)


def _canary(
    events: dict[str, dict[str, tuple[int, dict]]],
    nonce: str,
    actor: str,
    policy: str,
    message: str,
    operation: Operation,
) -> tuple[str, int, dict] | None:
    matches = [
        (audit_id, stages)
        for audit_id, stages in events.items()
        if any(_query(event).get("fieldManager") == [nonce] for _, event in stages.values())
    ]
    if not matches:
        return None
    [(audit_id, stages)] = matches
    event = _completed(stages)
    if event is None:
        return None
    if (
        event["verb"] != "create"
        or _effective(event) != actor
        or _query(event).get("dryRun") != ["All"]
        or not _rejected(event, policy, message)
        or event.get("requestObject", {}).get("metadata", {}).get("name") != operation.name
        or event["objectRef"].get("name") != operation.name
    ):
        raise ValueError("Native delegation audit canary did not verify the reviewed control")
    return audit_id, stages["ResponseComplete"][0], event


def _write_canary(
    target: RegisteredKindTarget,
    operation: Operation,
    actor: str,
    suffix: str,
    *,
    marked: bool,
) -> str:
    nonce = "delegation-audit-" + secrets.token_hex(16)
    body = operation.job()
    if not marked:
        del body["metadata"]["labels"]
        body["spec"]["template"]["metadata"]["labels"].clear()
    uri = _uri(operation) + "?" + urlencode({"dryRun": "All", "fieldManager": nonce})
    try:
        kube(
            target,
            ["--as=" + actor, "--as-group=system:masters", "create", "--raw", uri, "-f", "-"],
            input_data=json.dumps(body).encode(),
        )
    except CommandFailure as error:
        if error.timed_out or error.denial != ("admission", _policy(target, operation, suffix)):
            raise ValueError(
                "Native delegation audit canary did not reach reviewed admission"
            ) from None
    else:
        raise ValueError("Native delegation audit canary escaped its reviewed admission control")
    return nonce


def _live(target: RegisteredKindTarget) -> tuple[dict, audit.LogSnapshot]:
    policy = target.delegation_audit_policy
    if (
        policy is None
        or not target.docker_host.startswith("unix:///")
        or json.loads(kube(target, ["get", "--raw", "/version"]))["gitVersion"] != "v1.35.0"
    ):
        raise ValueError("Delegation audit requires the reviewed registered kind v1.35.0 target")
    scope, policy_hash = audit.approved_scope(policy)
    if scope.delegation_namespaces != namespaces(target):
        raise ValueError("Reviewed audit policy does not cover all delegation Job APIs")
    node = audit._control_plane(target)
    server = audit._check_apiserver(target, node, policy_hash)
    count, start = audit.audit_metrics(kube(target, ["get", "--raw", "/metrics"]))
    snapshot = audit._log_snapshot(target, node)
    if snapshot.rotated or not 0 < snapshot.size <= audit.MAX_SLICE_BYTES:
        raise ValueError("Native delegation audit requires one intact bounded log")
    return {
        "controlPlaneId": node,
        "apiServerUid": server,
        "processStart": start,
        "policySha256": policy_hash,
        "fileIdentity": snapshot.identity,
        "eventCount": count,
    }, snapshot


def _unchanged(before: dict, after: dict) -> None:
    if (
        any(before.get(key) != value for key, value in after.items() if key != "eventCount")
        or after["eventCount"] < before["eventCount"]
    ):
        raise ValueError("Native delegation audit source changed or lost continuity")


def _capture(
    target: RegisteredKindTarget,
    operation: Operation,
    source: dict,
    nonce: str,
    actor: str,
    suffix: str,
    message: str,
) -> tuple[bytes, dict[str, dict[str, tuple[int, dict]]], tuple[str, int, dict]]:
    deadline = time.monotonic() + 5
    node = source["controlPlaneId"]
    while True:
        snapshot = audit._log_snapshot(target, node)
        if (
            snapshot.identity != source["fileIdentity"]
            or snapshot.rotated
            or not 0 < snapshot.size <= audit.MAX_SLICE_BYTES
        ):
            raise ValueError("Native delegation audit rotated or exceeded its byte bound")
        data = audit._read_range(target, node, 0, snapshot.size)
        events = _read_events(data, operation)
        canary = _canary(
            events, nonce, actor, _policy(target, operation, suffix), message, operation
        )
        if canary is not None:
            current, last = _live(target)
            _unchanged(source, current)
            last.unchanged_from(snapshot)
            return data, events, canary
        if time.monotonic() >= deadline:
            raise ValueError("Native delegation audit lacks the required boundary witness")
        time.sleep(0.1)


def _outcomes(
    events: dict[str, dict[str, tuple[int, dict]]],
    target: RegisteredKindTarget,
    operation: Operation,
) -> tuple[tuple[str, ...], bool]:
    accepted: list[str] = []
    inconclusive = False
    launcher = _launcher(target, operation)
    for stages in events.values():
        event = _completed(stages)
        if event is None:
            inconclusive = True
            continue
        if _query(event).get("dryRun") == ["All"]:
            continue
        code = event["responseStatus"]["code"]
        body = event.get("responseObject") or {}
        meta = body.get("metadata") or {}
        if code in (200, 201) and (body.get("apiVersion"), body.get("kind")) == ("batch/v1", "Job"):
            if meta.get("namespace") != operation.namespace or not meta.get("name"):
                inconclusive = True
            elif meta["name"] == operation.name:
                if code == 201 and audit._is_uid(meta.get("uid")):
                    accepted.append(meta["uid"])
                    inconclusive |= _effective(event) != launcher
                else:
                    inconclusive = True
        elif (
            code == 403
            and event.get("annotations", {}).get(AUTHORIZATION) == "forbid"
            and event["responseStatus"].get("reason") == "Forbidden"
        ):
            continue
        elif _rejected(event):
            continue
        else:
            inconclusive = True
    return tuple(sorted(set(accepted))), inconclusive or len(accepted) > 1


def start(target: RegisteredKindTarget, operation: Operation) -> dict:
    """Record the reviewed native boundary before creating the observer binding."""
    try:
        source, _ = _live(target)
        actor = "delegation-audit-foreign"
        nonce = _write_canary(target, operation, actor, "-reservation", marked=False)
        data, events, (audit_id, offset, event) = _capture(
            target, operation, source, nonce, actor, "-reservation", RESERVATION_DENIAL
        )
        accepted, inconclusive = _outcomes(events, target, operation)
        if accepted or inconclusive:
            raise ValueError("An earlier Job request cannot be excluded from this launch")
        return {
            **source,
            "startUtc": event["stageTimestamp"],
            "startAuditId": audit_id,
            "startByte": offset,
            "startDigest": _sha(data[:offset]),
        }
    except (AttributeError, KeyError, TypeError, json.JSONDecodeError):
        raise ValueError("Native delegation audit preflight evidence is malformed") from None


def proof_capture(target: RegisteredKindTarget, operation: Operation) -> Path:
    """Locate the original attempt's private raw native audit capture."""
    return target.directory / f"{target.name}.delegation-proof-{operation.launcher}.jsonl"


def verify_receipt(
    target: RegisteredKindTarget, operation: Operation, gate: dict, interval: dict
) -> None:
    """Verify a prior closure before performing or confirming observer release."""
    path = proof_capture(target, operation).with_suffix(".json")
    try:
        proof = json.loads(audit.read_private(path, 65536))
        if (
            proof["target"] != target.reviewed_identity()
            or proof["operationDigest"] != operation.digest
            or proof["startAuditId"] != gate["auditStart"]["startAuditId"]
            or proof["startUtc"] != gate["auditStart"]["startUtc"]
            or proof["cutoff"] != gate["cutoff"]
            or any(proof[key] != interval[key] for key in ("startUtc", "endUtc", "cutoff"))
            or _sha(json.dumps(proof, sort_keys=True).encode()) != interval["proofDigest"]
        ):
            raise ValueError
    except (OSError, KeyError, TypeError, ValueError):
        raise ValueError("Withdrawal disposition differs from the original audit proof") from None


def finish(target: RegisteredKindTarget, operation: Operation, gate: dict) -> Disposition:
    """Inspect the original native stream through verified revocation and cutoff."""
    try:
        anchor = gate["auditStart"]
        cutoff = launch_gate.timestamp(gate["cutoff"])
        if datetime.now(cutoff.tzinfo) < cutoff:
            raise ValueError("The original launch cutoff has not passed")
        source, _ = _live(target)
        _unchanged(anchor, source)
        actor = _launcher(target, operation)
        nonce = _write_canary(target, operation, actor, "-marker", marked=True)
        data, events, (end_id, _, event) = _capture(
            target, operation, source, nonce, actor, "-marker", CUTOFF_DENIAL
        )
        offset = anchor["startByte"]
        start_time = audit._timestamp(anchor["startUtc"])
        end_time = _event_time(event, "stageTimestamp")
        if (
            type(offset) is not int
            or not 0 < offset <= len(data)
            or _sha(data[:offset]) != anchor["startDigest"]
            or not start_time < cutoff <= _event_time(event, "requestReceivedTimestamp") <= end_time
        ):
            raise ValueError("Native delegation audit differs from the original launch interval")
        accepted, inconclusive = _outcomes(events, target, operation)
        proof = {
            "target": target.reviewed_identity(),
            "operationDigest": operation.digest,
            "startUtc": anchor["startUtc"],
            "endUtc": event["stageTimestamp"],
            "startAuditId": anchor["startAuditId"],
            "endAuditId": end_id,
            "cutoff": gate["cutoff"],
            "nativeLogDigest": _sha(data),
            "nativeLogEndByte": len(data),
            "source": source,
        }
        capture = proof_capture(target, operation)
        audit._save_capture(capture, data)
        launch_gate.record(capture.with_suffix(".json"), proof)
        interval = {key: proof[key] for key in ("startUtc", "endUtc", "cutoff")}
        interval["proofDigest"] = _sha(json.dumps(proof, sort_keys=True).encode())
        return Disposition(interval, accepted, inconclusive)
    except (AttributeError, KeyError, TypeError, json.JSONDecodeError):
        raise ValueError("Native delegation audit withdrawal evidence is malformed") from None
