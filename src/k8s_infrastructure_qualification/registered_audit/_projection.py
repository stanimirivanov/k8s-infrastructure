"""Project neutral Job and reader evidence without returning bodies."""

import json
from collections import Counter, defaultdict
from datetime import datetime
from typing import TypeGuard
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

from ._scope import CASES, DENIED, JOB, MAX_SLICE_BYTES, WINDOW_SECONDS, AuditScope, Document


def _timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError("Invalid native audit timestamp") from None
    if parsed.utcoffset() is None:
        raise ValueError("Native audit timestamp has no timezone")
    return parsed


def _read_capture(data: bytes, scope: AuditScope) -> dict[str, dict[str, Document]]:
    if not data or len(data) > MAX_SLICE_BYTES or not data.endswith(b"\n"):
        raise ValueError("Native audit slice is empty, oversized or incomplete")
    events: dict[str, dict[str, Document]] = defaultdict(dict)
    try:
        for row in data.splitlines():
            event = json.loads(row)
            audit_id, stage = _validate_event(event, scope)
            if stage in events[audit_id]:
                raise ValueError
            events[audit_id][stage] = event
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError("Native audit slice failed identity, scope or schema validation") from None
    return events


def _completed(stages: dict[str, Document], code: int) -> Document:
    if set(stages) != {"RequestReceived", "ResponseComplete"}:
        raise ValueError("Expected native audit request did not have both matching stages")
    start = stages["RequestReceived"]
    end = stages["ResponseComplete"]
    fields = ("user", "verb", "requestURI", "level", "requestReceivedTimestamp")
    if (
        any(start.get(key) != end.get(key) for key in fields)
        or end["responseStatus"]["code"] != code
        or _timestamp(end["stageTimestamp"]) < _timestamp(start["stageTimestamp"])
    ):
        raise ValueError("Native audit request stages or response code disagree")
    return end


def _operation_uri(uri: str) -> str:
    # kubectl sets its reviewed HTTP client's timeout as a transport query
    # parameter. Preserve dry-run, the selectors and every other parameter.
    parsed = urlsplit(uri)
    query = parse_qs(parsed.query, keep_blank_values=True)
    if query.get("timeout") != ["5s"]:
        return uri
    del query["timeout"]
    return parsed._replace(query=urlencode(query, doseq=True)).geturl()


def _request(
    events: dict[str, dict[str, Document]], user: str, verb: str, uri: str, code: int
) -> Document:
    matches = [
        stages
        for stages in events.values()
        if any(
            event["user"]["username"] == user
            and event["verb"] == verb
            and _operation_uri(event["requestURI"]) == uri
            for event in stages.values()
        )
    ]
    if len(matches) != 1:
        raise ValueError("Native audit request was missing or duplicated")
    return _completed(matches[0], code)


def _job_uid(event: Document, scope: AuditScope) -> str:
    identity = {"name": JOB, "namespace": scope.namespace}
    for key in ("requestObject", "responseObject"):
        body = event.get(key)
        if (
            not isinstance(body, dict)
            or body.get("kind") != "Job"
            or body.get("apiVersion") != "batch/v1"
            or not isinstance(body.get("metadata"), dict)
            or any(body["metadata"].get(field) != value for field, value in identity.items())
        ):
            raise ValueError("Native audit Job body identity did not match the synthetic request")
    uid = event["responseObject"]["metadata"].get("uid")
    if not _is_uid(uid):
        raise ValueError("Native audit response did not contain a server-assigned Job UID")
    return uid


def _is_uid(value: object) -> TypeGuard[str]:
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def _verify_window(
    events: dict[str, dict[str, Document]], scope: AuditScope, case: str, uid: str
) -> Document:
    requests = scope.window(case, uid)
    first, last = [_request(events, scope.reader, *requests[index], 200) for index in (0, 3)]
    start = _timestamp(first["requestReceivedTimestamp"])
    end = _timestamp(last["stageTimestamp"])
    if not 0 < (end - start).total_seconds() <= WINDOW_SECONDS:
        raise ValueError("Native audit refresh window exceeded its bounded duration")
    reader_events = []
    independent: Counter[str] = Counter()
    for stages in events.values():
        event = next(iter(stages.values()))
        if not start <= _timestamp(event["requestReceivedTimestamp"]) <= end:
            continue
        user = event["user"]["username"]
        if user == scope.reader:
            completed = _completed(stages, 200)
            if _timestamp(completed["stageTimestamp"]) > end:
                raise ValueError("Native audit read completed outside its refresh window")
            reader_events.append(completed)
        else:
            is_controller = user.startswith("system:serviceaccount:kube-system:") or user in {
                "system:kube-controller-manager",
                "system:kube-scheduler",
            }
            independent["controller" if is_controller else "owner"] += 1
    reader_events.sort(key=lambda event: _timestamp(event["requestReceivedTimestamp"]))
    observed = tuple(
        (event["verb"], _operation_uri(event["requestURI"])) for event in reader_events
    )
    if observed != requests:
        raise ValueError("Native audit refresh had an unexpected request or incomplete reads")
    return {
        "startUtc": first["requestReceivedTimestamp"],
        "endUtc": last["stageTimestamp"],
        "expectedReads": len(requests) - 2,
        "unexpectedMutationAttempts": 0,
        "readAuditIds": [event["auditID"] for event in reader_events[1:-1]],
        "boundaryAuditIds": [first["auditID"], last["auditID"]],
        "otherReviewedActors": dict(independent),
    }


def verify_capture(data: bytes, scope: AuditScope, live_uid: str) -> Document:
    """Project a complete, scoped audit slice without including any bodies."""
    events = _read_capture(data, scope)
    captured = _request(events, scope.creator, "create", scope.jobs, 201)
    body_ids = {
        event["auditID"]
        for stages in events.values()
        for event in stages.values()
        if event["level"] == "RequestResponse"
    }
    if body_ids != {captured["auditID"]} or _job_uid(captured, scope) != live_uid:
        raise ValueError("Native audit create count or live Job UID differed")
    controls = {
        "deniedWrite": _request(events, scope.reader, "create", DENIED, 403),
        "deniedDryRunWrite": _request(events, scope.reader, "create", DENIED + "?dryRun=All", 403),
    }
    windows = {case: _verify_window(events, scope, case, live_uid) for case in CASES}
    normal = windows["normal"]
    recovery = windows["recovery"]
    if _timestamp(normal["endUtc"]) >= _timestamp(recovery["startUtc"]) or any(
        _timestamp(event["stageTimestamp"]) >= _timestamp(normal["startUtc"])
        for event in [captured, *controls.values()]
    ):
        raise ValueError("Native Job create, negative controls and refresh windows must be serial")
    return {
        "jobCreate": {"auditId": captured["auditID"], "jobUid": live_uid, "successfulCreates": 1},
        "negativeControls": dict.fromkeys(controls, 403),
        "negativeControlAuditIds": {name: event["auditID"] for name, event in controls.items()},
        "refreshWindows": windows,
    }


def _validated_stage(event: Document) -> str:
    stage: str = event["stage"]
    if stage == "RequestReceived":
        if "responseStatus" in event:
            raise ValueError
        return stage
    if stage not in {"ResponseStarted", "ResponseComplete", "Panic"}:
        raise ValueError
    status = event.get("responseStatus")
    if not isinstance(status, dict) or type(status.get("code")) is not int:
        raise ValueError
    return stage


def _validate_event(event: Document, scope: AuditScope) -> tuple[str, str]:
    if event["apiVersion"] != "audit.k8s.io/v1" or event["kind"] != "Event":
        raise ValueError
    audit_id = event["auditID"]
    if not _is_uid(audit_id):
        raise ValueError
    stage = _validated_stage(event)
    identity = event["user"]["username"]
    if _timestamp(event["stageTimestamp"]) < _timestamp(event["requestReceivedTimestamp"]):
        raise ValueError
    body_scope = (
        scope.creator_group in event["user"].get("groups", [])
        and event["verb"] == "create"
        and urlsplit(event["requestURI"]).path == scope.jobs
    )
    if identity not in scope.users and body_scope:
        if event["level"] != "RequestResponse":
            raise ValueError
    elif (
        identity not in scope.users
        or event["level"] != "Metadata"
        or "requestObject" in event
        or "responseObject" in event
    ):
        raise ValueError
    return audit_id, stage
