"""Exercise the private native audit evidence contract."""

import hashlib
import io
import json
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import UUID

from scripts.providers.local_kind import registered_qualification as qualification
from src.k8s_infrastructure_qualification.registered_audit import (
    AuditScope,
    NativeSource,
    verify_capture,
)

NAMESPACE = "qualification-audit"
READER = f"system:serviceaccount:{NAMESPACE}:neutral-reader"
CREATOR = f"system:serviceaccount:{NAMESPACE}:neutral-creator"
GROUP = f"system:serviceaccounts:{NAMESPACE}"
UID = "e361616a-950c-4c08-8b2f-94c00283eab0"
SCOPE = AuditScope(NAMESPACE, NAMESPACE, frozenset({READER, "reviewed-owner"}))
START = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)


def native_capture(kind: str = "complete") -> bytes:
    return encode_rows(native_rows(kind))


def native_calls(kind: str) -> list[tuple[str, str, str, int]]:
    base_job = f"/apis/batch/v1/namespaces/{NAMESPACE}/jobs"
    configmaps = f"/api/v1/namespaces/{NAMESPACE}/configmaps"
    denied = "/api/v1/namespaces/default/configmaps"
    calls = [
        (CREATOR, "create", base_job, 201),
        (READER, "create", denied, 403),
        (READER, "create", denied + "?dryRun=All", 403),
    ]
    for case in ("normal", "recovery"):
        calls.extend(
            [
                (READER, "list", configmaps + f"?labelSelector=audit-window%3D{case}-start", 200),
                (READER, "get", base_job + "/neutral-audit-job", 200),
                (
                    READER,
                    "list",
                    f"/api/v1/namespaces/{NAMESPACE}/pods?labelSelector=batch.kubernetes.io%2Fcontroller-uid%3D{UID}",
                    200,
                ),
                (READER, "list", configmaps + f"?labelSelector=audit-window%3D{case}-end", 200),
            ]
        )
    if kind == "unexpected mutation":
        calls.insert(6, (READER, "create", denied + "?dryRun=All", 403))
    if kind == "independent owner":
        calls.insert(6, ("reviewed-owner", "create", denied + "?dryRun=All", 403))
    return calls


def native_rows(kind: str = "complete") -> list[dict]:
    """Use native Kubernetes field and stage names with harmless body content."""
    calls = native_calls(kind)
    job = {
        "kind": "Job",
        "apiVersion": "batch/v1",
        "metadata": {"name": "neutral-audit-job", "namespace": NAMESPACE},
    }
    rows = []
    for index, (user, verb, uri, code) in enumerate(calls, start=1):
        event = {
            "apiVersion": "audit.k8s.io/v1",
            "kind": "Event",
            "auditID": str(UUID(int=index)),
            "level": "RequestResponse" if user == CREATOR else "Metadata",
            "verb": verb,
            "requestURI": uri,
            "user": {"username": user, "groups": [GROUP] if user == CREATOR else []},
            "requestReceivedTimestamp": (START + timedelta(seconds=index)).isoformat(),
        }
        rows.append(
            {
                **event,
                "stage": "RequestReceived",
                "stageTimestamp": event["requestReceivedTimestamp"],
            }
        )
        completed = {
            **event,
            "stage": "ResponseComplete",
            "responseStatus": {"code": code},
            "stageTimestamp": (START + timedelta(seconds=index, milliseconds=20)).isoformat(),
        }
        if user == CREATOR:
            completed["requestObject"] = job
            completed["responseObject"] = {**job, "metadata": {**job["metadata"], "uid": UID}}
        if kind == "metadata body" and index == 5:
            completed["responseObject"] = {"sensitive": "body-must-stay-private"}
        if kind != "missing completion" or index != 5:
            rows.append(completed)
    return rows


def encode_rows(rows: list[dict]) -> bytes:
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def expected_projection(normal: dict, recovery: dict) -> dict:
    def audit_id(index: int) -> str:
        return str(UUID(int=index))

    return {
        "jobCreate": {"auditId": audit_id(1), "jobUid": UID, "successfulCreates": 1},
        "negativeControls": {"deniedWrite": 403, "deniedDryRunWrite": 403},
        "negativeControlAuditIds": {"deniedWrite": audit_id(2), "deniedDryRunWrite": audit_id(3)},
        "refreshWindows": {
            "normal": {
                "startUtc": "2026-12-01T00:00:04+00:00",
                "endUtc": "2026-12-01T00:00:08.020000+00:00",
                "expectedReads": 2,
                "unexpectedMutationAttempts": 0,
                "readAuditIds": [audit_id(5), audit_id(6)],
                "boundaryAuditIds": [audit_id(4), audit_id(8)],
                "otherReviewedActors": normal,
            },
            "recovery": {
                "startUtc": "2026-12-01T00:00:09+00:00",
                "endUtc": "2026-12-01T00:00:12.020000+00:00",
                "expectedReads": 2,
                "unexpectedMutationAttempts": 0,
                "readAuditIds": [audit_id(10), audit_id(11)],
                "boundaryAuditIds": [audit_id(9), audit_id(12)],
                "otherReviewedActors": recovery,
            },
        },
    }


class NativeAuditEvidenceTest(unittest.TestCase):
    def test_unknown_owner_stage_is_refused_before_attribution(self):
        rows = native_rows("independent owner")
        rows[12]["stage"] = "private-stage"
        with self.assertRaisesRegex(ValueError, "schema validation"):
            verify_capture(encode_rows(rows), SCOPE, UID)

    def test_malformed_response_is_a_safe_refusal_for_each_actor(self):
        rows = native_rows("independent owner")
        for index in (1, 3, 5, 9, 13):
            original = rows[index]
            for status in (
                None,
                [],
                "private-status",
                {},
                {"code": True},
                {"code": "201"},
                {"code": float(original["responseStatus"]["code"])},
            ):
                rows[index] = original | {"responseStatus": status}
                with self.subTest(index=index, status=status):
                    with self.assertRaisesRegex(ValueError, "schema validation") as failure:
                        verify_capture(encode_rows(rows), SCOPE, UID)
                    self.assertNotIn("private", str(failure.exception))
            rows[index] = {key: value for key, value in original.items() if key != "responseStatus"}
            with self.assertRaisesRegex(ValueError, "schema validation"):
                verify_capture(encode_rows(rows), SCOPE, UID)
            rows[index] = original

    def test_exact_projection_across_independent_slice_edges(self):
        rows = native_rows("independent owner")
        start, end = rows[12:14]
        witness = rows[:12] + rows[14:]
        controller = {"username": "system:kube-scheduler"}
        scope = replace(SCOPE, users=SCOPE.users | {controller["username"]})
        for actor, user in (("owner", start["user"]), ("controller", controller)):
            request = start | {"user": user}
            response = end | {"user": user, "responseStatus": {"code": 404}}
            watch = response | {
                "stage": "ResponseStarted",
                "verb": "watch",
                "requestURI": "/api/v1/pods?watch=true",
                "responseStatus": {"code": 200},
            }
            panic = response | {"stage": "Panic", "responseStatus": {"code": 500}}
            for fragment in ([request, response], [request], [response], [watch], [panic]):
                with self.subTest(actor=actor, stages=[row["stage"] for row in fragment]):
                    self.assertEqual(
                        verify_capture(encode_rows(witness + fragment), scope, UID),
                        expected_projection({actor: 1}, {}),
                    )

    def test_receipt_time_determines_inclusive_window_even_for_late_completion(self):
        rows = native_rows("independent owner")
        end = rows.pop(13)
        rows.pop(12)
        for received, normal, recovery in (
            ("03.999999", {}, {}),
            ("04", {"owner": 1}, {}),
            ("08.020000", {"owner": 1}, {}),
            ("08.020001", {}, {}),
            ("09", {}, {"owner": 1}),
            ("12.020001", {}, {}),
        ):
            end["requestReceivedTimestamp"] = f"2026-12-01T00:00:{received}+00:00"
            end["stageTimestamp"] = "2026-12-01T00:00:13+00:00"
            with self.subTest(received=received):
                self.assertEqual(
                    verify_capture(encode_rows(rows + [end]), SCOPE, UID),
                    expected_projection(normal, recovery),
                )

    def test_invalid_independent_evidence_outside_windows(self):
        rows = native_rows("independent owner")
        end = rows.pop(13)
        rows.pop(12)
        end["requestReceivedTimestamp"] = START.isoformat()
        for change in (
            {"stage": None},
            {"stage": "Unknown"},
            {"responseStatus": None},
            {"stage": "RequestReceived"},
            {"stageTimestamp": "private"},
            {"stageTimestamp": (START - timedelta(seconds=1)).isoformat()},
        ):
            with (
                self.subTest(change=change),
                self.assertRaisesRegex(ValueError, "schema validation"),
            ):
                verify_capture(encode_rows(rows + [end | change]), SCOPE, UID)
        with self.assertRaisesRegex(ValueError, "schema validation"):
            verify_capture(encode_rows(rows + [end, end]), SCOPE, UID)

    def test_native_fragments_cannot_replace_witness_success(self):
        for index in (1, 3, 5, 9, 19):
            for change in (
                {"stage": "Panic"},
                {"stage": "ResponseStarted"},
                {"responseStatus": {"code": 500}},
            ):
                rows = native_rows()
                rows[index].update(change)
                with self.subTest(index=index, change=change), self.assertRaises(ValueError):
                    verify_capture(encode_rows(rows), SCOPE, UID)

    def test_kubectl_transport_timeout_preserves_semantic_audit_matching(self):
        rows = native_rows()
        for row in rows:
            uri = row["requestURI"]
            row["requestURI"] += ("&" if "?" in uri else "?") + "timeout=5s"
        native = "".join(json.dumps(row) + "\n" for row in rows).encode()
        self.assertEqual(verify_capture(native, SCOPE, UID)["jobCreate"]["jobUid"], UID)
        with self.assertRaises(ValueError):
            verify_capture(native.replace(b"dryRun=All", b"dryRun=Other"), SCOPE, UID)
        with self.assertRaises(ValueError):
            verify_capture(native.replace(b"timeout=5s", b"timeout=6s"), SCOPE, UID)

    def test_malformed_stage_and_identity_gaps(self):
        data = native_capture()
        for malformed in (
            b"",
            data[:-1],
            data + data,
            data.replace(b"audit.k8s.io/v1", b"unknown"),
            data.replace(b"RequestResponse", b"Metadata"),
            data.replace(b"00000000-", b"invalid-"),
            data.replace(b"+00:00", b""),
            data.replace(b"2026-", b"private-"),
            data.replace(b'"code": 201', b'"code": 403'),
            data.replace(b'"kind": "Job"', b'"kind": "Pod"'),
            data.replace(UID.encode(), b"invalid"),
            data.replace(b"controller-uid", b"other"),
            data.replace(b"00:00:07.020000", b"00:00:27.020000"),
            data.replace(b"00:00:03.020000", b"00:00:04.020000"),
        ):
            with self.assertRaises(ValueError) as error:
                verify_capture(malformed, SCOPE, UID)
            self.assertNotIn("private-", str(error.exception))

    def test_read_must_finish_inside_its_window(self):
        rows = native_rows()
        rows[9]["stageTimestamp"] = rows[-1]["stageTimestamp"]
        with self.assertRaises(ValueError):
            verify_capture(b"".join(json.dumps(row).encode() + b"\n" for row in rows), SCOPE, UID)

    def test_changed_uid_or_incomplete_scoped_windows_refuse_evidence(self):
        for variant in ("missing completion", "unexpected mutation", "metadata body"):
            with self.subTest(variant=variant), self.assertRaises(ValueError) as failure:
                verify_capture(native_capture(variant), SCOPE, UID)
            self.assertNotIn("body-must-stay-private", str(failure.exception))
        with self.assertRaises(ValueError):
            verify_capture(native_capture(), SCOPE, "0d160890-4b54-4fdc-b989-221ae0594d18")


def policy_file(directory: Path, users: tuple[str, ...] = (READER,)) -> Path:
    policy_path = directory / "policy.json"
    policy = json.dumps(
        {
            "apiVersion": "audit.k8s.io/v1",
            "kind": "Policy",
            "omitManagedFields": True,
            "rules": [
                {"level": "Metadata", "users": list(users)},
                {
                    "level": "RequestResponse",
                    "verbs": ["create"],
                    "namespaces": [NAMESPACE],
                    "userGroups": [GROUP],
                    "resources": [{"group": "batch", "resources": ["jobs"]}],
                },
                {"level": "None"},
            ],
        }
    ).encode()
    policy_path.write_bytes(policy)
    policy_path.chmod(0o600)
    return policy_path


class RegisteredAuditTest(unittest.TestCase):
    def target(self, state_dir: str) -> qualification.QualificationTarget:
        return qualification.QualificationTarget(
            consumer="qual-demo",
            docker_context="default",
            state_root=Path(state_dir),
            profile="isolated-network-local",
            https_port=18453,
            registration="qualification/demo",
            cluster="neutral-qualification",
            provider_revision="a" * 40,
            selected_kubeconfig=Path("/fixture/kubeconfig"),
            expected_uid="7acdeebd-5c0d-4c59-b9d0-06e3a617c2ff",
        )

    def test_handled_audit_failure_removes_only_the_created_namespace(self):
        namespace = {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {"name": NAMESPACE, "uid": UID},
        }
        audit = qualification.registered_audit
        with TemporaryDirectory() as path:
            target = self.target(path)
            delete = Mock()
            witness = replace(
                audit.witness,
                source=replace(audit.source, get=Mock(return_value={})),
                create_identified=Mock(return_value=namespace),
                kube=Mock(),
                token_client=Mock(side_effect=ValueError("token request failed")),
                uid_delete=delete,
            )
            with (
                patch.object(NativeSource, "control_plane", return_value="a" * 64),
                patch.object(NativeSource, "check_apiserver", return_value=UID),
                patch.object(audit.runtime, "incarnation", return_value=target.expected_uid),
                self.assertRaisesRegex(ValueError, "token request failed"),
            ):
                witness.qualify(target, policy_file(target.directory))
            delete.assert_called_once_with(target, namespace)

    def run_collection(self, target, policy, destination, expected):
        argv = [
            "registered_qualification",
            target.name,
            target.registration,
            target.provider_revision,
            str(target.directory),
            str(target.selected_kubeconfig),
            target.expected_uid,
            target.docker_host,
            str(target.https_port),
            target.consumer,
            str(policy),
            "[]",
            str(destination),
        ]
        with (
            patch("sys.argv", argv),
            patch.object(qualification.runtime, "registered_operation", return_value=nullcontext()),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(qualification.main(), expected)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(
            err.getvalue(),
            "Registered substrate qualification refused. Inspect private evidence.\n"
            if expected
            else "",
        )

    def check_collection_replay(self, target, policy, destination, receipt, data):
        source = target.directory / "native-audit.jsonl"
        receipt_path = target.directory / "substrate-qualification.json"
        malformed = data.replace(b'"code": 201', b'"code": "private-status"')
        for sample, exit_code in ((malformed, 1), (data, 0)):
            source.write_bytes(sample)
            receipt["capabilities"]["audit"]["nativeLog"].update(
                endByte=7 + len(sample), sliceSha256=hashlib.sha256(sample).hexdigest()
            )
            receipt_path.write_text(json.dumps(receipt))
            self.run_collection(target, policy, destination, exit_code)
            if exit_code:
                self.assertEqual(list(destination.iterdir()), [])
        self.assertEqual((destination / "audit-collection.json").stat().st_mode & 0o777, 0o600)

    def test_collection_writes_exact_private_snapshot_and_refuses_tampering(self):
        with TemporaryDirectory() as path:
            target = self.target(path)
            policy_path = policy_file(target.directory)
            policy = policy_path.read_bytes()
            data = native_capture()
            source = target.directory / "native-audit.jsonl"
            source.touch(mode=0o600)
            receipt: dict = {
                **qualification.target_identity(target),
                "approvedAuditPolicySha256": hashlib.sha256(policy).hexdigest(),
                "outcome": "qualified",
                "capabilities": {
                    "network": {"clusterDNS": True},
                    "database": {"postgresReadWrite": True},
                    "workflows": {"neutralExecution": True},
                    "audit": {
                        **verify_capture(data, SCOPE, UID),
                        "policySha256": hashlib.sha256(policy).hexdigest(),
                        "nativeLog": {
                            "controlPlaneId": "a" * 64,
                            "privateSlice": "native-audit.jsonl",
                            "path": qualification.registered_audit.AUDIT_FILE,
                            "apiServerUid": UID,
                            "fileIdentity": "1:123",
                            "auditFailuresObserved": 0,
                            "rotationDuringCapture": False,
                            "startByte": 7,
                            "endByte": len(data) + 7,
                            "sliceSha256": hashlib.sha256(data).hexdigest(),
                        },
                        "scope": {
                            "namespace": NAMESPACE,
                            "jobCreatorNamespace": NAMESPACE,
                            "metadataUsers": [READER],
                            "verifiedNeutralReader": READER,
                        },
                        "fixturesRemoved": True,
                    },
                },
            }
            receipt_path = target.directory / "substrate-qualification.json"
            receipt_path.touch(mode=0o600)
            destination = target.directory / "collection"
            destination.mkdir(0o700)
            with (
                patch.object(
                    qualification.runtime, "incarnation", return_value=target.expected_uid
                ),
                patch.object(NativeSource, "control_plane", return_value="a" * 64),
                patch.object(NativeSource, "check_apiserver", return_value=UID),
            ):
                self.check_collection_replay(target, policy_path, destination, receipt, data)
                result = json.loads((destination / "audit-collection.json").read_bytes())
                self.assertEqual((destination / "native-audit.jsonl").read_bytes(), data)
                self.assertEqual((destination / "native-audit.jsonl").stat().st_mode & 0o777, 0o600)
                self.assertEqual(
                    result["capabilities"]["audit"]["nativeLog"]["sliceSha256"],
                    hashlib.sha256(data).hexdigest(),
                )
                audit = result["capabilities"]["audit"]
                native = audit["nativeLog"]
                for change in (
                    {"startByte": -1, "endByte": len(data) - 1},
                    {"startByte": True, "endByte": len(data) + 1},
                    {"endByte": len(data) + 8},
                    {"fileIdentity": "unknown"},
                    {"apiServerUid": target.expected_uid},
                    {"controlPlaneId": "b" * 64},
                    {"rotationDuringCapture": True},
                    {"auditFailuresObserved": 1},
                    {"path": "other"},
                    {"requestObject": "body-must-stay-private"},
                ):
                    with self.subTest(change=change), self.assertRaises(ValueError) as error:
                        qualification.registered_audit.collect(
                            target, policy_path, audit | {"nativeLog": native | change}, destination
                        )
                    self.assertNotIn("body-must-stay-private", str(error.exception))
                with (
                    patch("os.replace", side_effect=InterruptedError),
                    self.assertRaises(InterruptedError),
                ):
                    qualification.collect_audit(target, policy_path, destination)
                self.assertEqual((destination / "native-audit.jsonl").read_bytes(), data)
                self.assertFalse(list(destination.glob(".record.*")))
                source.write_bytes(data.replace(b"neutral-audit-job", b"edited-audit-job"))
                self.run_collection(target, policy_path, destination, 1)
                with self.assertRaisesRegex(ValueError, "digest"):
                    qualification.collect_audit(target, policy_path, destination)


class CaptureBoundaryTest(unittest.TestCase):
    def test_exact_native_policy_precedence(self):
        from scripts.providers.local_kind.registered_audit import audit_scope

        expected: dict = {
            "apiVersion": "audit.k8s.io/v1",
            "kind": "Policy",
            "omitManagedFields": True,
            "rules": [
                {"level": "Metadata", "users": [READER, "reviewed-owner"]},
                {
                    "level": "RequestResponse",
                    "verbs": ["create"],
                    "namespaces": [NAMESPACE],
                    "userGroups": [GROUP],
                    "resources": [{"group": "batch", "resources": ["jobs"]}],
                },
                {"level": "None"},
            ],
        }
        self.assertEqual(audit_scope(expected), SCOPE)
        for change in (
            {"extra": True},
            {"rules": [{"namespaces": ["default"]}, *expected["rules"]]},
        ):
            with self.assertRaises(ValueError):
                audit_scope(expected | change)
        for previous, new in (
            (NAMESPACE, "default"),
            (GROUP, "system:serviceaccounts:kube-system"),
            (READER, "reviewed-reader"),
            (GROUP, "unexpected"),
        ):
            with self.assertRaises(ValueError):
                audit_scope(json.loads(json.dumps(expected).replace(previous, new)))
        changed = json.loads(json.dumps(expected))
        changed["rules"][0]["namespaces"] = [NAMESPACE]
        with self.assertRaises(ValueError):
            audit_scope(changed)
        changed = json.loads(json.dumps(expected))
        changed["rules"][0], changed["rules"][1] = changed["rules"][1], changed["rules"][0]
        with self.assertRaises(ValueError):
            audit_scope(changed)

    def test_healthy_audit_metrics_allow_an_uninstantiated_error_series(self):
        from scripts.providers.local_kind.registered_audit import audit_metrics

        baseline = "# TYPE apiserver_audit_event_total counter\napiserver_audit_event_total 25\nprocess_start_time_seconds 1.85e+09\n"
        self.assertEqual(audit_metrics(baseline), (25, "1.85e+09"))
        with self.assertRaises(ValueError):
            audit_metrics(baseline + 'apiserver_audit_error_total{plugin="log"} 1\n')
        with self.assertRaises(ValueError):
            audit_metrics("process_start_time_seconds 1.85e+09\n")
