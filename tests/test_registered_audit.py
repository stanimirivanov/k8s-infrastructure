"""Exercise the private native audit evidence contract."""

import hashlib
import json
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

from scripts.providers.local_kind import registered_qualification as qualification
from scripts.providers.local_kind.registered_audit import (
    AuditScope,
    verify_capture,
    verify_status_capture,
)

NAMESPACE = "qualification-audit"
READER = f"system:serviceaccount:{NAMESPACE}:neutral-reader"
CREATOR = f"system:serviceaccount:{NAMESPACE}:neutral-creator"
GROUP = f"system:serviceaccounts:{NAMESPACE}"
UID = "e361616a-950c-4c08-8b2f-94c00283eab0"
SCOPE = AuditScope(NAMESPACE, NAMESPACE, frozenset({READER, "reviewed-owner"}))
START = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)


def native_capture(kind: str = "complete") -> bytes:
    """Use native Kubernetes field and stage names with harmless body content."""
    job = {
        "kind": "Job",
        "apiVersion": "batch/v1",
        "metadata": {"name": "neutral-audit-job", "namespace": NAMESPACE},
    }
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
    return "".join(json.dumps(row) + "\n" for row in rows).encode()


class NativeAuditEvidenceTest(unittest.TestCase):
    def test_exact_job_uid_and_both_refresh_windows(self):
        verified = verify_capture(native_capture("independent owner"), SCOPE, UID)
        self.assertEqual(verified["jobCreate"]["jobUid"], UID)
        self.assertEqual(verified["jobCreate"]["successfulCreates"], 1)
        self.assertEqual(
            verified["negativeControls"], {"deniedWrite": 403, "deniedDryRunWrite": 403}
        )
        self.assertEqual(set(verified["refreshWindows"]), {"normal", "recovery"})
        self.assertEqual(verified["refreshWindows"]["normal"]["expectedReads"], 2)
        self.assertEqual(verified["refreshWindows"]["normal"]["unexpectedMutationAttempts"], 0)
        self.assertEqual(verified["refreshWindows"]["normal"]["otherReviewedActors"], {"owner": 1})
        self.assertNotIn("requestObject", json.dumps(verified))
        self.assertNotIn("responseObject", json.dumps(verified))

    def test_kubectl_transport_timeout_preserves_semantic_audit_matching(self):
        rows = [json.loads(row) for row in native_capture().splitlines()]
        for row in rows:
            uri = row["requestURI"]
            row["requestURI"] += ("&" if "?" in uri else "?") + "timeout=5s"
        native = "".join(json.dumps(row) + "\n" for row in rows).encode()
        self.assertEqual(verify_capture(native, SCOPE, UID)["jobCreate"]["jobUid"], UID)
        with self.assertRaises(ValueError):
            verify_capture(native.replace(b"dryRun=All", b"dryRun=Other"), SCOPE, UID)
        with self.assertRaises(ValueError):
            verify_capture(native.replace(b"timeout=5s", b"timeout=6s"), SCOPE, UID)

    def test_changed_uid_or_incomplete_scoped_windows_refuse_evidence(self):
        for variant in ("missing completion", "unexpected mutation", "metadata body"):
            with self.subTest(variant=variant), self.assertRaises(ValueError) as failure:
                verify_capture(native_capture(variant), SCOPE, UID)
            self.assertNotIn("body-must-stay-private", str(failure.exception))
        with self.assertRaises(ValueError):
            verify_capture(native_capture(), SCOPE, "0d160890-4b54-4fdc-b989-221ae0594d18")


class StatusCredentialAuditTest(unittest.TestCase):
    def test_exact_native_credential_operations_require_metadata_only(self):
        namespace = "qual-status-demo-status-proof"
        issuer = f"system:serviceaccount:{namespace}:status-issuer"
        outsider = f"system:serviceaccount:{namespace}:status-unapproved"
        witness = f"system:serviceaccount:{namespace}:status-witness"
        scope = AuditScope(NAMESPACE, NAMESPACE, frozenset({READER, issuer, outsider, witness}))
        requests = f"/api/v1/namespaces/{namespace}/serviceaccounts"
        endpoint = f"{requests}/status-client/token"
        reviews = "/apis/authentication.k8s.io/v1/tokenreviews"
        operations = [
            (outsider, endpoint, 403),
            (issuer, f"{requests}/status-unapproved/token", 403),
            (issuer, endpoint, 201),
            (witness, reviews, 201),
            (witness, reviews, 201),
            (issuer, endpoint, 403),
            (witness, reviews, 201),
        ]
        rows: list[dict] = []
        for index, (user, uri, code) in enumerate(operations, 1):
            event = {
                "apiVersion": "audit.k8s.io/v1",
                "kind": "Event",
                "auditID": str(UUID(int=index)),
                "level": "Metadata",
                "verb": "create",
                "requestURI": uri + "?timeout=5s",
                "user": {"username": user},
                "requestReceivedTimestamp": (START + timedelta(seconds=index)).isoformat(),
                "stageTimestamp": (START + timedelta(seconds=index)).isoformat(),
            }
            rows.extend(
                [
                    {**event, "stage": "RequestReceived"},
                    {**event, "stage": "ResponseComplete", "responseStatus": {"code": code}},
                ]
            )

        def capture():
            return "".join(json.dumps(event) + "\n" for event in rows).encode()

        verified = verify_status_capture(capture(), scope, namespace, 1)
        self.assertEqual(verified["level"], "Metadata")
        self.assertEqual(
            [row["auditId"] for row in verified["operations"]],
            [str(UUID(int=n)) for n in range(1, 8)],
        )
        self.assertEqual(
            [row["responseCode"] for row in verified["operations"]],
            [403, 403, 201, 201, 201, 403, 201],
        )
        with self.assertRaises(ValueError):
            verify_status_capture(capture(), scope, namespace, 2)
        rows[5]["responseObject"] = {"status": {"token": "synthetic-sensitive-value"}}
        with self.assertRaises(ValueError) as rejected:
            verify_status_capture(capture(), scope, namespace, 1)
        self.assertNotIn("synthetic-sensitive-value", str(rejected.exception))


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
            with (
                patch.object(audit, "approved_scope", return_value=(SCOPE, "f" * 64)),
                patch.object(audit, "_control_plane", return_value="a" * 64),
                patch.object(audit, "_check_apiserver", return_value=UID),
                patch.object(audit.runtime, "incarnation", return_value=target.expected_uid),
                patch.object(audit, "get", return_value={}),
                patch.object(audit, "kube", side_effect=[json.dumps(namespace), "", ""]),
                patch.object(
                    audit, "_token_client", side_effect=ValueError("token request failed")
                ),
                patch.object(audit, "uid_delete") as delete,
            ):
                with self.assertRaisesRegex(ValueError, "token request failed"):
                    audit.qualify(target, Path("/fixture/audit-policy.json"))
                delete.assert_called_once_with(target, namespace)

    def test_collection_writes_exact_private_snapshot_and_refuses_tampering(self):
        with TemporaryDirectory() as path:
            target = self.target(path)
            policy_path = target.directory / "policy.json"
            policy = json.dumps(
                {
                    "apiVersion": "audit.k8s.io/v1",
                    "kind": "Policy",
                    "omitManagedFields": True,
                    "rules": [
                        {"level": "Metadata", "users": [READER]},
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
            data = native_capture()
            source = target.directory / "native-audit.jsonl"
            source.write_bytes(data)
            source.chmod(0o600)
            receipt = {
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
            receipt_path.write_text(json.dumps(receipt))
            receipt_path.chmod(0o600)
            destination = target.directory / "collection"
            destination.mkdir(0o700)
            with (
                patch.object(
                    qualification.runtime, "incarnation", return_value=target.expected_uid
                ),
                patch.object(
                    qualification.registered_audit, "_control_plane", return_value="a" * 64
                ),
                patch.object(qualification.registered_audit, "_check_apiserver"),
            ):
                result = qualification.collect_audit(target, policy_path, destination)
                self.assertEqual((destination / "native-audit.jsonl").read_bytes(), data)
                self.assertEqual((destination / "native-audit.jsonl").stat().st_mode & 0o777, 0o600)
                self.assertEqual(
                    result["capabilities"]["audit"]["nativeLog"]["sliceSha256"],
                    hashlib.sha256(data).hexdigest(),
                )
                source.write_bytes(data.replace(b"neutral-audit-job", b"edited-audit-job"))
                with self.assertRaisesRegex(ValueError, "digest"):
                    qualification.collect_audit(target, policy_path, destination)


class CaptureBoundaryTest(unittest.TestCase):
    def test_exact_native_policy_precedence(self):
        from scripts.providers.local_kind.registered_audit import audit_scope

        expected = {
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
