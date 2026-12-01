"""Verify native audit evidence on the locked registered qualification target."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory, mkstemp
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

from ...capabilities.database.qualification import get, uid_delete
from ...capabilities.delegated_argo.policy import resource
from ...local_kind import CommandFailure
from . import runtime
from .kubernetes import kube
from .minimal_demo.delegation import status_token
from .minimal_demo.delegation.probe import _token_client
from .minimal_demo.delegation.storage import PROBE_IMAGE
from .profile import LABEL, RegisteredKindTarget

if TYPE_CHECKING:
    from .registered_qualification import QualificationTarget

MAX_SLICE_BYTES = 1024**2
NATIVE_CAPTURE = "native-audit.jsonl"
JOB = "neutral-audit-job"
DENIED = "/api/v1/namespaces/default/configmaps"
CASES = ("normal", "recovery")
WINDOW_SECONDS = 15
READER = "neutral-reader"
CREATOR = "neutral-creator"


@dataclass(frozen=True)
class AuditScope:
    """Record the reviewed Job scope and exact metadata principals."""

    namespace: str
    creator_namespace: str
    users: frozenset[str]

    @property
    def reader(self) -> str:
        return f"system:serviceaccount:{self.namespace}:{READER}"

    @property
    def creator(self) -> str:
        return f"system:serviceaccount:{self.creator_namespace}:{CREATOR}"

    def receipt(self) -> dict:
        """Describe the exact reviewed audit scope in the evidence."""
        return {
            "namespace": self.namespace,
            "jobCreatorNamespace": self.creator_namespace,
            "metadataUsers": sorted(self.users),
            "verifiedNeutralReader": self.reader,
        }

    @property
    def creator_group(self) -> str:
        return f"system:serviceaccounts:{self.creator_namespace}"

    @property
    def jobs(self) -> str:
        return f"/apis/batch/v1/namespaces/{self.namespace}/jobs"

    def window(self, case: str, uid: str) -> tuple[tuple[str, str], ...]:
        """Use distinct native requests to delimit the selected refresh."""
        base = f"/api/v1/namespaces/{self.namespace}"
        start = urlencode({"labelSelector": f"audit-window={case}-start"})
        end = urlencode({"labelSelector": f"audit-window={case}-end"})
        pods = urlencode({"labelSelector": f"batch.kubernetes.io/controller-uid={uid}"})
        return (
            ("list", f"{base}/configmaps?{start}"),
            ("get", f"{self.jobs}/{JOB}"),
            ("list", f"{base}/pods?{pods}"),
            ("list", f"{base}/configmaps?{end}"),
        )


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Native audit timestamp has no timezone")
    return parsed


def _read_capture(data: bytes, scope: AuditScope) -> dict[str, dict[str, dict]]:
    if not data or len(data) > MAX_SLICE_BYTES or not data.endswith(b"\n"):
        raise ValueError("Native audit slice is empty, oversized or incomplete")
    events: dict[str, dict[str, dict]] = defaultdict(dict)
    try:
        for row in data.splitlines():
            event = json.loads(row)
            if event["apiVersion"] != "audit.k8s.io/v1" or event["kind"] != "Event":
                raise ValueError
            audit_id = event["auditID"]
            if not _is_uid(audit_id):
                raise ValueError
            stage = event["stage"]
            identity = event["user"]["username"]
            _timestamp(event["requestReceivedTimestamp"])
            _timestamp(event["stageTimestamp"])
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
            if stage in events[audit_id]:
                raise ValueError
            events[audit_id][stage] = event
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError("Native audit slice failed identity, scope or schema validation") from None
    return events


def _completed(stages: dict[str, dict], code: int) -> dict:
    if set(stages) != {"RequestReceived", "ResponseComplete"}:
        raise ValueError("Expected native audit request did not have both matching stages")
    start = stages["RequestReceived"]
    end = stages["ResponseComplete"]
    fields = ("user", "verb", "requestURI", "level", "requestReceivedTimestamp")
    if (
        any(start.get(key) != end.get(key) for key in fields)
        or end.get("responseStatus", {}).get("code") != code
        or _timestamp(start["requestReceivedTimestamp"]) > _timestamp(start["stageTimestamp"])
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


def _request(events: dict[str, dict[str, dict]], user: str, verb: str, uri: str, code: int) -> dict:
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


def _job_uid(event: dict, scope: AuditScope) -> str:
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


def _is_uid(value: object) -> bool:
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def _verify_window(
    events: dict[str, dict[str, dict]], scope: AuditScope, case: str, uid: str
) -> dict:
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
            reader_events.append(_completed(stages, 200))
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


def verify_capture(data: bytes, scope: AuditScope, live_uid: str) -> dict:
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


AUDIT_DIR = "/var/log/qualification-audit"
AUDIT_FILE = AUDIT_DIR + "/audit.log"
POLICY_FILE = "/etc/kubernetes/qualification-audit-policy.json"
AUDIT_FLAGS = {
    f"--audit-policy-file={POLICY_FILE}",
    f"--audit-log-path={AUDIT_FILE}",
    "--audit-log-mode=blocking-strict",
    "--audit-log-format=json",
    "--audit-log-maxsize=16",
    "--audit-log-maxbackup=4",
    "--audit-log-maxage=1",
}
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
AUDIT_ENTRY = re.compile(r"audit(?:-[0-9T.:-]+)?\.log(?:\.gz)?")
FILE_INVENTORY = """
test -d "$1" && test ! -L "$1"
for path in "$1"/*; do
    test -f "$path" && test ! -L "$path" || exit 1
    printf '%s ' "${path##*/}"
    stat -c '%d:%i %s %u %a' -- "$path"
done
"""


def _synthetic_namespace(namespace: str) -> bool:
    return (
        DNS_LABEL.fullmatch(namespace) is not None
        and namespace != "default"
        and not namespace.startswith("kube-")
    )


def audit_scope(policy: object) -> AuditScope:
    """Accept only the native policy that is scoped for qualification."""
    try:
        if not isinstance(policy, dict) or set(policy) != {
            "apiVersion",
            "kind",
            "omitManagedFields",
            "rules",
        }:
            raise ValueError
        metadata, witness, fallback = policy["rules"]
        users = metadata["users"]
        [namespace] = witness["namespaces"]
        [group] = witness["userGroups"]
        prefix = "system:serviceaccounts:"
        if not group.startswith(prefix) or not _synthetic_namespace(namespace):
            raise ValueError
        creator_namespace = group.removeprefix(prefix)
        if not _synthetic_namespace(creator_namespace):
            raise ValueError
        if (
            policy["apiVersion"] != "audit.k8s.io/v1"
            or policy["kind"] != "Policy"
            or policy["omitManagedFields"] is not True
            or not isinstance(users, list)
            or not users
            or not all(
                isinstance(user, str)
                and re.fullmatch(r"[^\x00-\x1f\x7f*]+", user)
                and not user.isspace()
                and user != "system:anonymous"
                for user in users
            )
            or len(set(users)) != len(users)
            or metadata != {"level": "Metadata", "users": users}
            or witness
            != {
                "level": "RequestResponse",
                "verbs": ["create"],
                "namespaces": [namespace],
                "userGroups": [group],
                "resources": [{"group": "batch", "resources": ["jobs"]}],
            }
            or fallback != {"level": "None"}
        ):
            raise ValueError
        scope = AuditScope(namespace, creator_namespace, frozenset(users))
        if scope.reader not in scope.users or scope.creator in scope.users:
            raise ValueError
    except (AttributeError, TypeError, KeyError, ValueError):
        raise ValueError(
            "Reviewed native audit policy lacks the narrow neutral proof scope"
        ) from None
    return scope


def audit_metrics(metrics: str) -> tuple[int, str]:
    """Require a running audit counter and no native audit failures."""
    events = re.findall(r"^apiserver_audit_event_total ([0-9]+)$", metrics, re.MULTILINE)
    process = re.findall(
        r"^process_start_time_seconds ([0-9]+(?:\.[0-9]+)?(?:e[+\-]?[0-9]+)?)$",
        metrics,
        re.MULTILINE,
    )
    # The label vector has no series until a backend reports its first error.
    error_series = [
        line for line in metrics.splitlines() if line.startswith("apiserver_audit_error_total")
    ]
    if (
        len(events) != 1
        or len(process) != 1
        or any(
            not re.fullmatch(r'apiserver_audit_error_total\{plugin="[^"\n]+"\} 0', line)
            for line in error_series
        )
    ):
        raise ValueError("API server audit metrics are unavailable or report audit loss")
    return int(events[0]), process[0]


@dataclass(frozen=True)
class LogSnapshot:
    """Bind a file byte boundary and its retained native rotations."""

    identity: str
    size: int
    rotated: tuple[str, ...]

    def unchanged_from(self, start: LogSnapshot) -> None:
        if (
            self.identity != start.identity
            or self.rotated != start.rotated
            or self.size < start.size
            or self.size - start.size > MAX_SLICE_BYTES
        ):
            raise ValueError("Native audit slice rotated, shrank or exceeded its byte bound")


def _docker(target: QualificationTarget, args: list[str]) -> str:
    return runtime.command(_issued_client(target), ["docker", "--host", target.docker_host, *args])


def _control_plane(target: QualificationTarget) -> str:
    name = target.name + "-control-plane"
    inspected = json.loads(_docker(target, ["inspect", "--type", "container", name]))
    try:
        [node] = inspected
        labels = node["Config"]["Labels"]
        node_id = node["Id"]
        if (
            node["Name"] != "/" + name
            or labels.get("io.x-k8s.kind.cluster") != target.name
            or labels.get("io.x-k8s.kind.role") != "control-plane"
            or node["State"]["Running"] is not True
            or not re.fullmatch(r"[0-9a-f]{64}", node_id)
        ):
            raise ValueError
    except (TypeError, KeyError, ValueError):
        raise ValueError("Registered control-plane Docker identity differs") from None
    return node_id


def _check_apiserver(target: QualificationTarget, node: str, expected_policy: str) -> str:
    if runtime.incarnation(target) != target.expected_uid:
        raise ValueError("Registered audit target identity differs")
    if _control_plane(target) != node:
        raise ValueError("Registered control plane identity changed")
    policy_hash = _docker(target, ["exec", node, "sha256sum", "--", POLICY_FILE]).split()
    if policy_hash != [expected_policy, POLICY_FILE]:
        raise ValueError("Live native audit policy differs from the approved bytes")
    pod = get(target, "kube-system", "pod", "kube-apiserver-" + target.name + "-control-plane")
    try:
        [container] = pod["spec"]["containers"]
        flags = [
            argument
            for argument in [*container["command"], *container.get("args", [])]
            if argument.startswith("--audit-")
        ]
        apiserver_uid = pod["metadata"]["uid"]
        if (
            set(flags) != AUDIT_FLAGS
            or len(flags) != len(AUDIT_FLAGS)
            or container["name"] != "kube-apiserver"
            or pod["spec"]["nodeName"] != target.name + "-control-plane"
            or not _is_uid(apiserver_uid)
        ):
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError("Live API server audit settings differ from the approved policy") from None
    return apiserver_uid


def _log_snapshot(target: QualificationTarget, node: str) -> LogSnapshot:
    output = _docker(target, ["exec", node, "sh", "-ceu", FILE_INVENTORY, "audit", AUDIT_DIR])
    files = output.splitlines()
    if not 1 <= len(files) <= 5:
        raise ValueError("Native audit file inventory is unavailable or oversized")
    active = None
    rotated = []
    for row in files:
        fields = row.split()
        if len(fields) != 5:
            raise ValueError("Invalid native audit file metadata")
        name, identity, size, owner, mode = fields
        if (
            not AUDIT_ENTRY.fullmatch(name)
            or not re.fullmatch(r"[0-9]+:[0-9]+", identity)
            or not re.fullmatch(r"[0-9]+", size)
            or owner != "0"
            or mode != "600"
        ):
            raise ValueError("Native audit files lack the expected private identity or mode")
        if name == "audit.log":
            active = (identity, int(size))
        else:
            rotated.append(row)
    if active is None:
        raise ValueError("Native audit active log is absent")
    return LogSnapshot(*active, tuple(sorted(rotated)))


def _read_range(target: QualificationTarget, node: str, offset: int, count: int) -> bytes:
    output = _docker(
        target,
        [
            "exec",
            node,
            "dd",
            f"if={AUDIT_FILE}",
            "iflag=skip_bytes,count_bytes",
            f"skip={offset}",
            f"count={count}",
            "status=none",
        ],
    ).encode()
    if len(output) != count:
        raise ValueError("Native audit log range changed during the read")
    return output


def _issued_client(target: QualificationTarget) -> RegisteredKindTarget:
    return RegisteredKindTarget(
        target.consumer,
        target.name,
        registration=target.registration,
        kube_system_uid=target.expected_uid,
        provider_revision=target.provider_revision,
        evidence=target.directory,
        kubeconfig=target.path("kubeconfig"),
    )


def _binding(
    namespace: str, account_namespace: str, role: str, account: str, rules: list[dict]
) -> list[dict]:
    return [
        resource("Role", role, namespace, rules=rules),
        resource(
            "RoleBinding",
            role,
            namespace,
            roleRef={"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": role},
            subjects=[{"kind": "ServiceAccount", "name": account, "namespace": account_namespace}],
        ),
    ]


def _install_fixtures(target: QualificationTarget, scope: AuditScope, created: list[dict]) -> None:
    spaces = tuple(dict.fromkeys((scope.namespace, scope.creator_namespace)))
    if any(get(target, name, "namespace", name) for name in spaces):
        raise ValueError("Neutral audit qualification requires vacant approved namespaces")
    for name in spaces:
        result = json.loads(
            kube(
                target,
                ["create", "-f", "-", "-o", "json"],
                [
                    resource("Namespace", name, None),
                ],
            )
        )
        [item] = result.get("items", [result])
        if (
            item.get("kind") != "Namespace"
            or item.get("apiVersion") != "v1"
            or item["metadata"]["name"] != name
            or not _is_uid(item["metadata"].get("uid"))
        ):
            raise ValueError("Neutral audit namespace was not created with its approved identity")
        created.append(item)
    kube(
        target,
        ["create", "-f", "-"],
        [
            resource(
                "ServiceAccount",
                CREATOR,
                scope.creator_namespace,
                automountServiceAccountToken=False,
            ),
            resource("ServiceAccount", READER, scope.namespace, automountServiceAccountToken=False),
            *_binding(
                scope.namespace,
                scope.creator_namespace,
                CREATOR,
                CREATOR,
                [
                    {"apiGroups": ["batch"], "resources": ["jobs"], "verbs": ["create"]},
                ],
            ),
            *_binding(
                scope.namespace,
                scope.namespace,
                READER,
                READER,
                [
                    {
                        "apiGroups": ["batch"],
                        "resources": ["jobs"],
                        "resourceNames": [JOB],
                        "verbs": ["get"],
                    },
                    {"apiGroups": [""], "resources": ["configmaps", "pods"], "verbs": ["list"]},
                ],
            ),
        ],
    )


def _raw_create(client: RegisteredKindTarget, uri: str, body: dict) -> str:
    return runtime.command(
        client,
        [
            "kubectl",
            "--kubeconfig",
            str(client.path("kubeconfig")),
            "--context",
            client.context,
            "--request-timeout=5s",
            "create",
            "--raw",
            uri,
            "-f",
            "-",
        ],
        input_data=json.dumps(body).encode(),
    )


def _create_job(
    target: QualificationTarget, creator: RegisteredKindTarget, scope: AuditScope
) -> str:
    job = resource(
        "Job",
        JOB,
        scope.namespace,
        apiVersion="batch/v1",
        spec={
            "backoffLimit": 0,
            "activeDeadlineSeconds": 60,
            # The audit witness allocates a real UID without starting a workload.
            "suspend": True,
            "template": {
                "spec": {
                    "restartPolicy": "Never",
                    "automountServiceAccountToken": False,
                    "securityContext": {
                        "runAsNonRoot": True,
                        "runAsUser": 10001,
                        "seccompProfile": {"type": "RuntimeDefault"},
                    },
                    "nodeSelector": {
                        LABEL: target.consumer,
                        "k8s-infrastructure.io/role": "worker",
                    },
                    "containers": [
                        {
                            "name": "probe",
                            "image": PROBE_IMAGE,
                            "command": ["python", "-I", "-c", "pass"],
                            "securityContext": {
                                "allowPrivilegeEscalation": False,
                                "capabilities": {"drop": ["ALL"]},
                            },
                        }
                    ],
                }
            },
        },
    )
    response = json.loads(_raw_create(creator, scope.jobs, job))
    live = get(target, scope.namespace, "job", JOB)
    uid = live.get("metadata", {}).get("uid")
    if not _is_uid(uid) or response["metadata"].get("uid") != uid:
        raise ValueError("Synthetic Job response and independent live read had different identity")
    return uid


def _denied_controls(reader: RegisteredKindTarget) -> None:
    control = resource("ConfigMap", "neutral-write-control", "default")
    for uri in (DENIED, DENIED + "?dryRun=All"):
        try:
            _raw_create(reader, uri, control)
        except CommandFailure as error:
            if error.denial != ("authorization", "forbidden"):
                raise
        else:
            raise ValueError("Unexpected write permission for the read-only neutral audit identity")


def _refresh(reader: RegisteredKindTarget, scope: AuditScope, case: str, uid: str) -> None:
    with runtime.deadline(WINDOW_SECONDS):
        for index, (_, uri) in enumerate(scope.window(case, uid)):
            result = json.loads(kube(reader, ["get", "--raw", uri], request_timeout=5))
            if index == 1 and result.get("metadata", {}).get("uid") != uid:
                raise ValueError("Native neutral status read returned a different Job UID")


def _capture_evidence(
    target: QualificationTarget, node: str, start: LogSnapshot, verify: Callable[[bytes], dict]
) -> tuple[dict, bytes, int]:
    # ResponseComplete may follow the receipt of the final byte by kubectl.
    deadline = time.monotonic() + 5
    while True:
        end = _log_snapshot(target, node)
        end.unchanged_from(start)
        data = _read_range(target, node, start.size, end.size - start.size)
        _log_snapshot(target, node).unchanged_from(end)
        try:
            return verify(data), data, end.size
        except ValueError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


def read_private(path: Path, limit: int) -> bytes:
    """Read one bounded, dedicated Operations-owned file without redirection."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
        ):
            raise ValueError("Audit evidence requires a dedicated private file")
        data = stream.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError("Private audit evidence is empty or exceeds its bound")
    return data


def _save_capture(path: Path, data: bytes) -> None:
    descriptor, temporary = mkstemp(prefix=".native-audit.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def approved_scope(approved_policy: Path) -> tuple[AuditScope, str]:
    """Resolve the approved native audit scope and hash its exact bytes."""
    policy = read_private(approved_policy, 65536)
    return audit_scope(json.loads(policy)), hashlib.sha256(policy).hexdigest()


def collect(
    target: QualificationTarget, approved_policy: Path, audit: dict, destination: Path
) -> None:
    """Copy the exact native witness after verifying the private receipt."""
    scope, digest = approved_scope(approved_policy)
    if (
        audit["policySha256"] != digest
        or audit["scope"] != scope.receipt()
        or audit["fixturesRemoved"] is not True
    ):
        raise ValueError("Retained audit scope differs from the reviewed policy")
    native_log = audit["nativeLog"]
    node = _control_plane(target)
    if native_log["controlPlaneId"] != node:
        raise ValueError("Retained audit control plane identity differs")
    _check_apiserver(target, node, digest)
    data = read_private(target.directory / NATIVE_CAPTURE, MAX_SLICE_BYTES)
    if (
        hashlib.sha256(data).hexdigest() != native_log["sliceSha256"]
        or len(data) != native_log["endByte"] - native_log["startByte"]
    ):
        raise ValueError("Retained native audit size or digest differs")
    summary = verify_capture(data, scope, audit["jobCreate"]["jobUid"])
    if any(audit.get(key) != value for key, value in summary.items()):
        raise ValueError("Retained native audit proof differs from its summary")
    _check_apiserver(target, node, digest)
    _save_capture(destination / NATIVE_CAPTURE, data)


def _witness(
    target: QualificationTarget, scope: AuditScope, digest: str, node: str, apiserver_uid: str
) -> dict:
    primary = _issued_client(target)
    # The launcher's transient runtime also removes the token clients after a hard stop.
    with TemporaryDirectory(prefix=".audit-clients.") as path:
        creator = _token_client(primary, scope.creator_namespace, CREATOR, Path(path) / CREATOR)
        reader = _token_client(primary, scope.namespace, READER, Path(path) / READER)
        before, process_identity = audit_metrics(kube(target, ["get", "--raw", "/metrics"]))
        start = _log_snapshot(target, node)
        if start.size and _read_range(target, node, start.size - 1, 1) != b"\n":
            raise ValueError("Native audit log does not start on a complete record boundary")
        uid = _create_job(target, creator, scope)
        _denied_controls(reader)
        for case in CASES:
            _refresh(reader, scope, case, uid)
        summary, data, end_offset = _capture_evidence(
            target, node, start, lambda data: verify_capture(data, scope, uid)
        )
        after, final_process = audit_metrics(kube(target, ["get", "--raw", "/metrics"]))
        _log_snapshot(target, node).unchanged_from(start)
        if (
            _check_apiserver(target, node, digest) != apiserver_uid
            or final_process != process_identity
            or after <= before
        ):
            raise ValueError("Native audit completeness could not be established")
    _save_capture(target.directory / NATIVE_CAPTURE, data)
    return {
        **summary,
        "policySha256": digest,
        "nativeLog": {
            "privateSlice": NATIVE_CAPTURE,
            "controlPlaneId": node,
            "apiServerUid": apiserver_uid,
            "path": AUDIT_FILE,
            "fileIdentity": start.identity,
            "startByte": start.size,
            "endByte": end_offset,
            "sliceSha256": hashlib.sha256(data).hexdigest(),
            "auditFailuresObserved": 0,
            "rotationDuringCapture": False,
        },
        "scope": scope.receipt(),
    }


def qualify(target: QualificationTarget, approved_policy: Path) -> dict:
    """Witness native Job admission and two read-only refreshes under the target lock."""
    scope, digest = approved_scope(approved_policy)
    node = _control_plane(target)
    apiserver_uid = _check_apiserver(target, node, digest)
    created: list[dict] = []
    try:
        _install_fixtures(target, scope, created)
        evidence = _witness(target, scope, digest, node, apiserver_uid)
    finally:
        if created and runtime.incarnation(target) != target.expected_uid:
            raise ValueError("Audit fixture cleanup requires the original cluster UID")
        for namespace in reversed(created):
            uid_delete(target, namespace)
            kube(
                target,
                [
                    "wait",
                    "--for=delete",
                    f"namespace/{namespace['metadata']['name']}",
                    "--timeout=120s",
                ],
            )
    return {**evidence, "fixturesRemoved": True}


def verify_status_capture(
    data: bytes, scope: AuditScope, namespace: str, review_count: int
) -> dict:
    """Verify a bounded metadata-only witness for credential requests."""
    events = _read_capture(data, scope)
    issuer = status_token.username(namespace, status_token.ISSUER)
    outsider = status_token.username(namespace, status_token.OUTSIDER)
    witness = status_token.username(namespace, status_token.WITNESS)
    endpoint = status_token.issuance_endpoint(namespace, status_token.ACCOUNT)
    other = status_token.issuance_endpoint(namespace, status_token.OUTSIDER)
    operations = []
    for stages in events.values():
        event = next(iter(stages.values()))
        user = event["user"]["username"]
        uri = _operation_uri(event["requestURI"])
        path = urlsplit(uri).path
        credential_endpoint = path == status_token.REVIEW_ENDPOINT or path.endswith("/token")
        if user not in {issuer, outsider, witness} or not credential_endpoint:
            continue
        if (
            event["verb"] != "create"
            or event["level"] != "Metadata"
            or any("impersonatedUser" in stage for stage in stages.values())
            or "ResponseComplete" not in stages
        ):
            raise ValueError("Status credential audit includes a mismatched request")
        code = stages["ResponseComplete"].get("responseStatus", {}).get("code")
        complete = _completed(stages, code)
        operations.append(
            {
                "requestReceivedTimestamp": complete["requestReceivedTimestamp"],
                "responseCompleteTimestamp": complete["stageTimestamp"],
                "auditId": complete["auditID"],
                "identity": user,
                "requestURI": uri,
                "responseCode": code,
            }
        )

    expected = [
        (outsider, endpoint, 403),
        (issuer, other, 403),
        (issuer, endpoint, 201),
        (witness, status_token.REVIEW_ENDPOINT, 201),
        (witness, status_token.REVIEW_ENDPOINT, 201),
        (issuer, endpoint, 403),
        *((witness, status_token.REVIEW_ENDPOINT, 201) for _ in range(review_count)),
    ]
    operations.sort(key=lambda event: _timestamp(event["requestReceivedTimestamp"]))
    if (
        review_count < 1
        or [(event["identity"], event["requestURI"], event["responseCode"]) for event in operations]
        != expected
    ):
        raise ValueError("Status credential audit does not contain the exact reviewed requests")
    return {"level": "Metadata", "operations": operations}


def qualify_status(
    target: QualificationTarget,
    approved_policy: Path,
    policy_digest: str,
    attempt: str,
    receipt: dict,
    publish: Callable[[str], None],
) -> None:
    """Bind the status proof to the reviewed live metadata-only audit policy."""
    namespace = status_token.fixture_namespace(target.consumer)
    scope, digest = approved_scope(approved_policy)
    users = {
        status_token.username(namespace, name)
        for name in (status_token.ISSUER, status_token.OUTSIDER, status_token.WITNESS)
    }
    if digest != policy_digest:
        raise ValueError("The live status audit policy differs from the reviewed policy digest")
    if users - scope.users or namespace in {scope.namespace, scope.creator_namespace}:
        raise ValueError("Reviewed audit needs the three exact status credential principals")
    node = _control_plane(target)
    api_server = _check_apiserver(target, node, digest)
    before, process_identity = audit_metrics(kube(target, ["get", "--raw", "/metrics"]))
    start = _log_snapshot(target, node)
    if start.size and _read_range(target, node, start.size - 1, 1) != b"\n":
        raise ValueError("Status credential audit is missing a complete record boundary")
    status_token.qualify(_issued_client(target), attempt, receipt, publish)
    audit, data, end_offset = _capture_evidence(
        target,
        node,
        start,
        lambda data: verify_status_capture(
            data, scope, namespace, receipt["retirement"]["revocationReviews"]
        ),
    )
    _log_snapshot(target, node).unchanged_from(start)
    after, final_process = audit_metrics(kube(target, ["get", "--raw", "/metrics"]))
    if _check_apiserver(target, node, digest) != api_server or final_process != process_identity:
        raise ValueError("The live API server changed during the status credential audit")
    if after <= before:
        raise ValueError("The native status credential audit did not record activity")
    receipt["audit"] = {
        **audit,
        "policySha256": digest,
        "apiServerUid": api_server,
        "captureSha256": hashlib.sha256(data).hexdigest(),
        "captureStartByte": start.size,
        "captureEndByte": end_offset,
    }
    publish("status-audited")
