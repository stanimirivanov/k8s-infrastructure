"""Prove expired delegation outcomes from a single native API audit stream."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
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


class AuditProofError(ValueError):
    """Carry a provider-written audit refusal suitable for Operations."""


@dataclass(frozen=True)
class Disposition:
    """Describe native acceptance and whether the interval excludes another Job."""

    interval: dict
    accepted: tuple[str, ...]
    unresolved: str | None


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


def _read_events(
    data: bytes, operation: Operation, process_start: datetime
) -> dict[str, dict[str, tuple[int, dict]]]:
    uri = _uri(operation)
    events: dict[str, dict[str, tuple[int, dict]]] = {}
    offset = 0
    for row in data.splitlines(keepends=True):
        offset += len(row)
        event = json.loads(row)
        if event["apiVersion"] != "audit.k8s.io/v1" or event["kind"] != "Event":
            raise AuditProofError("Invalid native audit Event")
        if _event_time(event, "stageTimestamp") < process_start:
            raise AuditProofError("Native delegation audit contains events from a prior process")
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
            raise AuditProofError("Invalid native delegation audit request identity")
        if event["verb"] == "patch":
            name = ref["name"]
            if parsed.path != f"{uri}/{name}":
                raise AuditProofError("Native Job PATCH has conflicting name")
            if name != operation.name:
                continue
        elif parsed.path != uri:
            raise AuditProofError("Native Job POST has conflicting scope")
        stages = events.setdefault(event["auditID"], {})
        if event["stage"] in stages:
            raise AuditProofError("Native delegation audit has duplicate request stages")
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
        raise AuditProofError("Native delegation audit request stages disagree")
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
        raise AuditProofError("Native delegation audit canary did not verify the reviewed control")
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
            raise AuditProofError(
                "Native delegation audit canary did not reach reviewed admission"
            ) from None
    else:
        raise AuditProofError(
            "Native delegation audit canary escaped its reviewed admission control"
        )
    return nonce


def _metrics(target: RegisteredKindTarget) -> tuple[int, str]:
    try:
        return audit.audit_metrics(kube(target, ["get", "--raw", "/metrics"]))
    except (OSError, ValueError):
        raise AuditProofError("Native audit metrics are unavailable or report audit loss") from None


def _live(target: RegisteredKindTarget, operation: Operation) -> tuple[dict, audit.LogSnapshot]:
    policy = target.delegation_audit_policy
    if (
        policy is None
        or not target.docker_host.startswith("unix:///")
        or json.loads(kube(target, ["get", "--raw", "/version"]))["gitVersion"] != "v1.35.0"
    ):
        raise AuditProofError(
            "Delegation audit requires the reviewed registered kind v1.35.0 target"
        )
    try:
        scope, policy_hash = audit.approved_scope(policy)
    except (OSError, ValueError):
        raise AuditProofError(
            "The reviewed delegation audit policy is unavailable or invalid"
        ) from None
    if (
        scope.delegation_namespace != namespaces(target)[1]
        or operation.namespace != scope.delegation_namespace
    ):
        raise AuditProofError("Reviewed audit policy does not cover this delegation Job namespace")
    try:
        node = audit._control_plane(target)
        server = audit._check_apiserver(target, node, policy_hash)
    except (OSError, ValueError):
        raise AuditProofError(
            "Native control plane, API server or audit policy could not be verified"
        ) from None
    count, start = _metrics(target)
    snapshot = _snapshot(target, node)
    return {
        "controlPlaneId": node,
        "apiServerUid": server,
        "processStart": start,
        "policySha256": policy_hash,
        "fileIdentity": snapshot.identity,
        "eventCount": count,
    }, snapshot


def _snapshot(target: RegisteredKindTarget, node: str) -> audit.LogSnapshot:
    try:
        snapshot = audit._log_snapshot(target, node)
    except (OSError, ValueError):
        raise AuditProofError("Native delegation audit file identity is unavailable") from None
    if snapshot.rotated or not 0 < snapshot.size <= audit.MAX_LOG_BYTES:
        raise AuditProofError("Native delegation audit requires one intact bounded log")
    return snapshot


def _unchanged(before: dict, after: dict) -> None:
    if (
        any(before.get(key) != value for key, value in after.items() if key != "eventCount")
        or after["eventCount"] < before["eventCount"]
    ):
        raise AuditProofError("Native delegation audit source changed or lost continuity")


def _capture(
    target: RegisteredKindTarget,
    operation: Operation,
    source: dict,
    nonce: str,
    actor: str,
    suffix: str,
    message: str,
) -> tuple[bytes, dict[str, dict[str, tuple[int, dict]]], tuple[str, int, dict], dict]:
    deadline = time.monotonic() + 5
    node = source["controlPlaneId"]
    try:
        process_start = datetime.fromtimestamp(float(source["processStart"]), UTC)
    except (OverflowError, OSError, ValueError):
        raise AuditProofError("Native delegation audit process start is invalid") from None
    while True:
        before, process = _metrics(target)
        snapshot = _snapshot(target, node)
        counted, counted_process = _metrics(target)
        if (
            snapshot.identity != source["fileIdentity"]
            or process != source["processStart"]
            or counted_process != process
        ):
            raise AuditProofError("Native delegation audit source changed during capture")
        try:
            data = b"".join(
                audit._read_range(
                    target, node, offset, min(audit.MAX_SLICE_BYTES, snapshot.size - offset)
                )
                for offset in range(0, snapshot.size, audit.MAX_SLICE_BYTES)
            )
        except (OSError, ValueError):
            raise AuditProofError("Native delegation audit file range could not be read") from None
        last = _snapshot(target, node)
        current, confirmed = _live(target, operation)
        _unchanged(source, current)
        if (
            last.identity != snapshot.identity
            or confirmed.identity != snapshot.identity
            or last.size < snapshot.size
            or confirmed.size < last.size
        ):
            raise AuditProofError("Native delegation audit file changed during capture")
        # Bracket the byte boundary with the counter before reading its prefix.
        # New records may append during the read, but the counted prefix must
        # contain every event recorded at that boundary, including unrelated ones.
        if (
            before == counted == data.count(b"\n")
            and current["eventCount"] >= counted
            and data.endswith(b"\n")
        ):
            events = _read_events(data, operation, process_start)
            canary = _canary(
                events, nonce, actor, _policy(target, operation, suffix), message, operation
            )
            if canary is not None:
                # Blocking-strict RequestReceived precedes admission. At the
                # closing canary any request eligible before cutoff has begun.
                data = data[: canary[1]]
                return (
                    data,
                    _read_events(data, operation, process_start),
                    canary,
                    {
                        **current,
                        "eventCount": data.count(b"\n"),
                        "verifiedEventCount": counted,
                    },
                )
            problem = "Native delegation audit lacks the required boundary witness"
        else:
            problem = "Native delegation audit event count does not match a stable complete log"
        if time.monotonic() >= deadline:
            raise AuditProofError(problem)
        time.sleep(0.1)


def _job_response(event: dict) -> dict:
    body = event.get("responseObject") or {}
    if (body.get("apiVersion"), body.get("kind")) == ("batch/v1", "Job"):
        return body.get("metadata") or {}
    return {}


def _accepted_uid(event: dict, operation: Operation) -> str | None:
    meta = _job_response(event)
    if (
        event["responseStatus"]["code"] == 201
        and (meta.get("namespace"), meta.get("name")) == (operation.namespace, operation.name)
        and audit._is_uid(meta.get("uid"))
        and _query(event).get("dryRun") != ["All"]
    ):
        return meta["uid"]
    return None


def _outcomes(
    events: dict[str, dict[str, tuple[int, dict]]],
    target: RegisteredKindTarget,
    operation: Operation,
) -> tuple[tuple[str, ...], str | None]:
    accepted: list[str] = []
    unresolved = None
    launcher = _launcher(target, operation)
    for stages in events.values():
        event = _completed(stages)
        if event is None:
            unresolved = unresolved or "Native audit still has unresolved requests"
            continue
        code = event["responseStatus"]["code"]
        meta = _job_response(event)
        if (
            code in (200, 201)
            and meta
            and event["verb"] == "patch"
            and meta.get("name") != operation.name
        ):
            unresolved = "Native Job PATCH has a conflicting response name"
            continue
        if _query(event).get("dryRun") == ["All"]:
            continue
        if uid := _accepted_uid(event, operation):
            accepted.append(uid)
            if _effective(event) != launcher:
                unresolved = (
                    "Native audit recorded acceptance outside the reviewed launcher identity"
                )
        elif code in (200, 201) and meta:
            if meta.get("namespace") != operation.namespace or meta.get("name") in (
                None,
                "",
                operation.name,
            ):
                unresolved = unresolved or "Native audit has an unverified Job response identity"
        elif (
            code == 403
            and event.get("annotations", {}).get(AUTHORIZATION) == "forbid"
            and event["responseStatus"].get("reason") == "Forbidden"
        ):
            continue
        elif _rejected(event):
            continue
        else:
            unresolved = unresolved or "Native audit still has unresolved requests"
    if len(accepted) > 1:
        unresolved = "Native audit recorded more than one Job acceptance"
    return tuple(sorted(set(accepted))), unresolved


def start(target: RegisteredKindTarget, operation: Operation) -> dict:
    """Record the reviewed native boundary before creating the observer binding."""
    try:
        source, _ = _live(target, operation)
        actor = "delegation-audit-foreign"
        nonce = _write_canary(target, operation, actor, "-reservation", marked=False)
        data, events, (audit_id, offset, event), source = _capture(
            target, operation, source, nonce, actor, "-reservation", RESERVATION_DENIAL
        )
        accepted, unresolved = _outcomes(events, target, operation)
        if unresolved:
            raise AuditProofError(unresolved)
        if accepted:
            raise AuditProofError("An earlier Job request cannot be excluded from this launch")
        return {
            **source,
            "startUtc": event["stageTimestamp"],
            "startAuditId": audit_id,
            "startByte": offset,
            "startDigest": _sha(data[:offset]),
        }
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        if isinstance(error, AuditProofError):
            raise
        raise AuditProofError("Native delegation audit preflight evidence is malformed") from None


def proof_capture(target: RegisteredKindTarget, operation: Operation) -> Path:
    """Locate the credential-free private projection of the native proof."""
    return target.directory / f"{target.name}.delegation-proof-{operation.launcher}.jsonl"


def _project(
    events: dict[str, dict[str, tuple[int, dict]]],
    target: RegisteredKindTarget,
    operation: Operation,
) -> bytes:
    launcher = _launcher(target, operation)
    rows = []
    for stages in events.values():
        completed = _completed(stages)
        for offset, event in stages.values():
            managers = _query(event).get("fieldManager", [])
            row = {
                "auditID": event["auditID"],
                "verb": event["verb"],
                "stage": event["stage"],
                "requestReceivedTimestamp": _event_time(
                    event, "requestReceivedTimestamp"
                ).isoformat(),
                "stageTimestamp": _event_time(event, "stageTimestamp").isoformat(),
                "launcherIsEffectiveUser": _effective(event) == launcher,
                "impersonated": bool(event.get("impersonatedUser")),
                "dryRun": _query(event).get("dryRun") == ["All"],
            }
            if len(managers) == 1:
                row["fieldManagerDigest"] = _sha(managers[0].encode())
            if event is completed:
                code = event["responseStatus"]["code"]
                if type(code) is int and 100 <= code <= 599:
                    row["responseCode"] = code
                row["admissionDenied"] = _rejected(event)
                if uid := _accepted_uid(event, operation):
                    row["verifiedJobUID"] = uid
            rows.append((offset, row))
    return "".join(json.dumps(row, sort_keys=True) + "\n" for _, row in sorted(rows)).encode()


def _read_proof(target: RegisteredKindTarget, operation: Operation) -> tuple[dict, bytes]:
    path = proof_capture(target, operation)
    proof = json.loads(audit.read_private(path.with_suffix(".json"), 65536))
    capture = audit.read_private(path, audit.MAX_SLICE_BYTES)
    if (
        proof["target"] != target.reviewed_identity()
        or proof["operationDigest"] != operation.digest
        or proof["captureDigest"] != _sha(capture)
    ):
        raise ValueError
    return proof, capture


def pending_before_cutoff(target: RegisteredKindTarget, operation: Operation, nonce: str) -> bool:
    """Check that the retained proof witnessed the qualifier's pending CREATE."""
    try:
        proof, capture = _read_proof(target, operation)
        digest = _sha(nonce.encode())
        [start] = [
            row
            for line in capture.splitlines()
            if (row := json.loads(line)).get("fieldManagerDigest") == digest
        ]
        return (
            start["verb"] == "create"
            and start["stage"] == "RequestReceived"
            and start["launcherIsEffectiveUser"] is True
            and audit._timestamp(start["requestReceivedTimestamp"])
            < launch_gate.timestamp(proof["cutoff"])
        )
    except (OSError, KeyError, TypeError, ValueError):
        return False


def closure_interval(receipt: dict) -> dict | None:
    """Return the versioned closure interval when its receipt fields agree."""
    if (
        type(receipt.get("version")) is not int
        or receipt["version"] != WITHDRAWAL_VERSION
        or receipt.get("reason") != CLOSED_REASON
        or receipt.get("profile") != "kind-recovery-qualification"
        or receipt.get("jobUID") is not None
        or receipt.get("podUIDs") != []
    ):
        return None
    interval = receipt.get("auditInterval")
    if (
        not isinstance(interval, dict)
        or interval.keys() != {"startUtc", "endUtc", "cutoff", "proofDigest"}
        or not isinstance(interval["proofDigest"], str)
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", interval["proofDigest"])
    ):
        return None
    try:
        start = audit._timestamp(interval["startUtc"])
        end = audit._timestamp(interval["endUtc"])
        return interval if start < launch_gate.timestamp(interval["cutoff"]) <= end else None
    except (TypeError, ValueError):
        return None


def verify_receipt(
    target: RegisteredKindTarget, operation: Operation, gate: dict, interval: dict
) -> None:
    """Verify a prior closure before performing or confirming observer release."""
    try:
        proof, _ = _read_proof(target, operation)
        if (
            proof["startAuditId"] != gate["auditStart"]["startAuditId"]
            or proof["startUtc"] != gate["auditStart"]["startUtc"]
            or proof["nativeLogStartDigest"] != gate["auditStart"]["startDigest"]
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
        if launch_gate.timestamp(launch_gate.utc_now()) < cutoff:
            raise AuditProofError("The original launch cutoff has not passed")
        source, _ = _live(target, operation)
        _unchanged(anchor, source)
        actor = _launcher(target, operation)
        nonce = _write_canary(target, operation, actor, "-marker", marked=True)
        data, events, (end_id, _, event), source = _capture(
            target, operation, source, nonce, actor, "-marker", CUTOFF_DENIAL
        )
        offset = anchor["startByte"]
        start_time = audit._timestamp(anchor["startUtc"])
        end_time = _event_time(event, "stageTimestamp")
        if (
            type(offset) is not int
            or not 0 < offset <= len(data)
            or _sha(data[:offset]) != anchor["startDigest"]
            or data[:offset].count(b"\n") != anchor["eventCount"]
            or not start_time < cutoff <= _event_time(event, "requestReceivedTimestamp") <= end_time
        ):
            raise AuditProofError(
                "Native delegation audit differs from the original launch interval"
            )
        accepted, unresolved = _outcomes(events, target, operation)
        projected = _project(events, target, operation)
        if not 0 < len(projected) <= audit.MAX_SLICE_BYTES:
            raise AuditProofError("Native delegation audit projection exceeds its byte bound")
        proof = {
            "target": target.reviewed_identity(),
            "operationDigest": operation.digest,
            "startUtc": anchor["startUtc"],
            "endUtc": event["stageTimestamp"],
            "startAuditId": anchor["startAuditId"],
            "endAuditId": end_id,
            "cutoff": gate["cutoff"],
            "nativeLogStartDigest": anchor["startDigest"],
            "nativeLogDigest": _sha(data),
            "nativeLogEndByte": len(data),
            "source": source,
            "captureDigest": _sha(projected),
            "acceptedJobUIDs": accepted,
            "unresolved": unresolved,
        }
        capture = proof_capture(target, operation)
        audit._save_capture(capture, projected)
        launch_gate.record(capture.with_suffix(".json"), proof)
        interval = {key: proof[key] for key in ("startUtc", "endUtc", "cutoff")}
        interval["proofDigest"] = _sha(json.dumps(proof, sort_keys=True).encode())
        return Disposition(interval, accepted, unresolved)
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        if isinstance(error, AuditProofError):
            raise
        raise AuditProofError("Native delegation audit withdrawal evidence is malformed") from None
