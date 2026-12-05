"""Exercise the existing withdrawal flow using native boundary fixtures."""

import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from scripts.kube.objects import reference
from scripts.local_kind import CommandFailure
from scripts.providers.local_kind import registered_audit, runtime
from scripts.providers.local_kind.minimal_demo.delegation import (
    cli,
    launch_gate,
    policy,
    withdrawal_audit,
)
from scripts.providers.local_kind.profile import RegisteredKindTarget

UID = "e361616a-950c-4c08-8b2f-94c00283eab0"
CLUSTER_UID = "d1da773d-98be-448e-929b-26c250b3cb2f"
SERVER_UID = "86c40522-f45d-49e0-8aba-b11d2eebc02b"
MARKER_UID = "e8ee05b1-5483-4f2d-8be8-7713f93b0008"
CUTOFF = "2026-12-03T22:28:22Z"
VAP_FAILURE = "validation.policy.admission.k8s.io/validation_failure"


def rejection(policy_name, message):
    return {
        "responseStatus": {
            "code": 422,
            "reason": "Invalid",
            "details": {
                "causes": [
                    {
                        "message": f"ValidatingAdmissionPolicy '{policy_name}' with binding '{policy_name}' denied request: {message}"
                    }
                ]
            },
        },
        "annotations": {
            VAP_FAILURE: json.dumps(
                [
                    {
                        "message": message,
                        "policy": policy_name,
                        "binding": policy_name,
                        "expressionIndex": 0,
                        "validationActions": ["Deny", "Audit"],
                    }
                ]
            )
        },
    }


class NativeWithdrawalCluster:
    def __init__(self, path):
        audit_policy = path / "audit-policy.json"
        self.target = RegisteredKindTarget(
            "fleetiq-recovery",
            "synth-sandbox",
            registration="synth/sandbox",
            kube_system_uid=CLUSTER_UID,
            provider_revision="a" * 40,
            evidence=path,
            kubeconfig=path / "kubeconfig",
            docker_host="unix:///synthetic-socket",
            delegation_audit_policy=audit_policy,
        )
        self.operation = policy.load_operation(
            self.target,
            {
                "target": self.target.reviewed_identity(),
                "namespace": "fleetiq-recovery-data",
                "name": "fresh-proof-job",
                "deadlineSeconds": 90,
                "observer": {"kind": "User", "name": "observer"},
                "launchWindowSeconds": 120,
                "podSpec": {
                    "securityContext": {"runAsUser": 65532, "runAsGroup": 65532},
                    "containers": [
                        {
                            "name": "probe",
                            "image": "probe@sha256:" + "1" * 64,
                            "command": ["python", "-I", "-c", "pass"],
                            "resources": {
                                "requests": {"cpu": "50m", "memory": "64Mi"},
                                "limits": {"cpu": "50m", "memory": "64Mi"},
                            },
                            "securityContext": {"readOnlyRootFilesystem": True},
                        }
                    ],
                },
            },
        )
        self.observer = ("RoleBinding", self.operation.observer_binding, self.operation.namespace)
        self.observer_stamp = {"uid": "observer-uid", "creationTimestamp": "2026-12-03T22:26:22Z"}
        self.desired = self.documents()
        self.desired[self.observer]["metadata"].update(self.observer_stamp)
        self.path = cli.withdrawal_path(self.target, self.operation)
        self.log: list[dict] = []
        self.after_cutoff = False
        self.interrupt = False
        self.canary_tail = False
        self.process_start = "1770000000"
        self.unwritten_events = 0
        self.append_during_capture = False
        self.file_id = "13:15"
        self.writes = []
        self.job: dict | None = None
        self.actor = (
            f"system:serviceaccount:fleetiq-recovery-demo-operations:{self.operation.launcher}"
        )
        self.marker = f"fleetiq-recovery-{self.operation.launcher}-job-marker"
        self.api = f"/apis/batch/v1/namespaces/{self.operation.namespace}/jobs"
        self.archived = (
            Path(__file__).parent / "fixtures/delegation-audit/fleetiq-156-late-denial.jsonl"
        )
        self.native_policy = {
            "apiVersion": "audit.k8s.io/v1",
            "kind": "Policy",
            "omitManagedFields": True,
            "rules": [
                {
                    "level": "RequestResponse",
                    "verbs": ["create", "patch"],
                    "namespaces": [self.operation.namespace],
                    "resources": [{"group": "batch", "resources": ["jobs"]}],
                },
                {"level": "Metadata", "users": ["system:serviceaccount:rehearsal:neutral-reader"]},
                {
                    "level": "RequestResponse",
                    "verbs": ["create"],
                    "namespaces": ["rehearsal"],
                    "userGroups": ["system:serviceaccounts:rehearsal"],
                    "resources": [{"group": "batch", "resources": ["jobs"]}],
                },
                {"level": "None"},
            ],
        }
        audit_policy.write_text(json.dumps(self.native_policy))
        audit_policy.chmod(0o600)
        # Represent a watched non-resource request before the reserved name.
        self.log.append(
            {
                "apiVersion": "audit.k8s.io/v1",
                "kind": "Event",
                "verb": "get",
                "requestURI": "/readyz",
                "stageTimestamp": "2026-12-03T22:26:10.000Z",
            }
        )

    def documents(self, cutoff=CUTOFF):
        items = {
            reference(item): item
            for item in policy.render(self.target, self.operation, launch_cutoff=cutoff)
        }
        items.pop(("RoleBinding", self.operation.launcher, self.operation.namespace))
        for key, item in items.items():
            item["metadata"]["resourceVersion"] = "51"
            if key[0] == "ValidatingAdmissionPolicy":
                item["metadata"]["uid"] = MARKER_UID
                item["metadata"]["generation"] = 1
                item["status"] = {"observedGeneration": 1, "typeChecking": {}}
        return items

    def bytes(self):
        return "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in self.log).encode()

    def request(self, number, *, path=None, at=None, verb="create", actor=None):
        timestamp = at or (
            "2026-12-03T22:28:40.050Z" if self.after_cutoff else "2026-12-03T22:26:20.050Z"
        )
        ref = {
            "apiGroup": "batch",
            "apiVersion": "v1",
            "namespace": self.operation.namespace,
            "resource": "jobs",
        }
        if verb == "patch":
            ref["name"] = self.operation.name
        event = {
            "apiVersion": "audit.k8s.io/v1",
            "kind": "Event",
            "level": "RequestResponse",
            "auditID": str(UUID(int=number)),
            "objectRef": ref,
            "verb": verb,
            "requestReceivedTimestamp": timestamp,
            "stageTimestamp": timestamp,
            "requestURI": path or self.api,
            "user": {"username": actor or self.actor},
            "stage": "RequestReceived",
        }
        self.log.append(event)
        return event

    def complete(self, event, **values):
        self.log.append(event | {"stage": "ResponseComplete", **values})

    def add_archived_denial(self):
        # The envelope fields, structured Status cause and VAP annotation
        # are synthesized. The two stages, cutoff timing and 422 are archived.
        for line in self.archived.read_text().splitlines():
            item = json.loads(line)
            event = {
                "apiVersion": "audit.k8s.io/v1",
                "kind": "Event",
                "level": item["level"],
                "auditID": item["auditID"],
                "objectRef": item["object"],
                "verb": item["verb"],
                "requestReceivedTimestamp": item["requestReceivedTimestamp"],
                "stageTimestamp": item["stageTimestamp"],
                "stage": item["stage"],
                "requestURI": "/apis/batch/v1/namespaces/fleetiq-recovery-data/jobs",
                "user": {"username": item["username"]},
            }
            if item["statusCode"]:
                event.update(
                    rejection(
                        "fleetiq-recovery-demo-launch-76af20f8d7d02d32105566fd-job-marker",
                        "Demo launcher CREATE window is closed",
                    )
                )
            self.log.append(event)

    def bind_attempt(self, *, opening=False, never_opened=False, job_uid=None):
        audit_start = withdrawal_audit.start(self.target, self.operation)
        gate = {
            "durationSeconds": 120,
            "observerBinding": self.observer_stamp,
            "auditStart": audit_start,
            "cutoff": CUTOFF,
        }
        if opening:
            gate["admissionMayOpen"] = {"markerPolicyUID": MARKER_UID}
        elif not never_opened:
            gate["activationIntent"] = {"verifiedAt": "2026-12-03T22:26:40Z"}
        if job_uid:
            gate["jobUID"] = job_uid
        launch_gate.record(
            launch_gate.receipt_path(self.target, self.operation),
            {
                **cli.gate_identity(self.target, self.operation, CLUSTER_UID),
                "launchGate": gate,
            },
        )
        self.after_cutoff = True

    def withdraw(self):
        return cli.withdraw(self.target, self.operation, CLUSTER_UID)

    def terminal_job(self):
        job = self.operation.job()
        job["metadata"]["uid"] = UID
        job["spec"].update(
            suspend=False,
            manualSelector=False,
            completionMode="NonIndexed",
            selector={"matchLabels": {"batch.kubernetes.io/controller-uid": UID}},
        )
        job["spec"]["template"]["metadata"]["labels"].update(
            {
                "batch.kubernetes.io/controller-uid": UID,
                "batch.kubernetes.io/job-name": self.operation.name,
                "controller-uid": UID,
                "job-name": self.operation.name,
            }
        )
        job["status"] = {"conditions": [{"type": "Complete", "status": "True"}]}
        return job

    def command(self, _target, args, *, input_data=None):
        cmd = args[6:]
        if args[0] == "docker":
            node = self.target.name + "-control-plane"
            if args[3:5] == ["inspect", "--type"]:
                return json.dumps(
                    [
                        {
                            "Name": "/" + node,
                            "Id": "a" * 64,
                            "State": {"Running": True},
                            "Config": {
                                "Labels": {
                                    "io.x-k8s.kind.cluster": self.target.name,
                                    "io.x-k8s.kind.role": "control-plane",
                                }
                            },
                        }
                    ]
                )
            if args[5] == "sha256sum":
                assert self.target.delegation_audit_policy is not None
                return f"{hashlib.sha256(self.target.delegation_audit_policy.read_bytes()).hexdigest()}  {registered_audit.POLICY_FILE}"
            if args[5] == "sh":
                return f"audit.log {self.file_id} {len(self.bytes())} 0 600\n"
            if args[5] == "bash" and args[11] == registered_audit.AUDIT_FILE:
                offset, count = map(int, args[12:14])
                assert 0 < count <= registered_audit.MAX_SLICE_BYTES
                original = self.bytes()
                if self.append_during_capture and offset + count == len(original):
                    self.log.append(
                        self.log[0] | {"userAgent": "appended after the sampled prefix"}
                    )
                return base64.b64encode(original[offset : offset + count]).decode()
        if args[5:8] == ["get", "namespace", "kube-system"]:
            return CLUSTER_UID
        if cmd[:3] == ["get", "namespace", "kube-system"]:
            return json.dumps({"metadata": {"uid": CLUSTER_UID}})
        if cmd[:3] == ["get", "--raw", "/version"]:
            return '{"gitVersion": "v1.35.0"}'
        if cmd[:3] == ["get", "--raw", "/metrics"]:
            return f"apiserver_audit_event_total {len(self.log) + self.unwritten_events}\nprocess_start_time_seconds {self.process_start}\n"
        if cmd[:4] == ["-n", "kube-system", "get", "pod"]:
            return json.dumps(
                {
                    "spec": {
                        "nodeName": self.target.name + "-control-plane",
                        "containers": [
                            {
                                "name": "kube-apiserver",
                                "command": [
                                    "kube-apiserver",
                                    *sorted(registered_audit.AUDIT_FLAGS),
                                ],
                            }
                        ],
                    },
                    "metadata": {"uid": SERVER_UID},
                }
            )
        if cmd[2:4] == ["create", "--raw"]:
            assert input_data is not None
            actor = cmd[0].removeprefix("--as=")
            job = json.loads(input_data)
            event = self.request(10 + len(self.log), path=cmd[4], actor="original-owner")
            is_launcher = actor == self.actor
            message = (
                "Demo launcher CREATE window is closed"
                if is_launcher
                else "Only the reviewed launcher may create the reserved Job"
            )
            suffix = "-marker" if is_launcher else "-reservation"
            name = self.marker.removesuffix("-marker") + suffix
            self.complete(
                event,
                objectRef=event["objectRef"] | {"name": job["metadata"]["name"]},
                impersonatedUser={"username": actor},
                requestObject=job,
                **rejection(name, message),
            )
            if self.canary_tail and is_launcher:
                tail = self.request(42, at="2026-12-03T22:28:41.000Z")
                self.complete(tail, responseStatus={"code": 504})
            raise CommandFailure("Native denial", denial=("admission", name))
        if cmd[:3] == ["get", "-f", "-"]:
            assert input_data is not None
            requested = json.loads(input_data)["items"]
            return json.dumps(
                {
                    "items": [
                        self.desired[key]
                        for item in requested
                        if (key := reference(item)) in self.desired
                    ]
                }
            )
        if cmd[:5] == ["-n", self.operation.namespace, "get", "job", self.operation.name]:
            return json.dumps(self.job) if self.job else ""
        if cmd[:4] == ["-n", self.operation.namespace, "get", "pods"]:
            return '{"items":[]}'
        if cmd[:2] == ["delete", "--raw"]:
            assert cmd[2].endswith("/" + self.operation.observer_binding)
            if self.interrupt:
                self.interrupt = False
                raise OSError("interrupted before observer deletion")
            disposition = json.loads(self.path.read_text())
            self.writes.append(disposition.get("reason"))
            del self.desired[self.observer]
            return "{}"
        raise AssertionError(f"Unexpected synthetic command {cmd}")


class WithdrawalAuditTests(unittest.TestCase):
    def setUp(self):
        fixed_clock = patch.object(launch_gate, "utc_now", return_value="2026-12-03T22:29:00Z")
        fixed_clock.start()
        self.addCleanup(fixed_clock.stop)

    def test_native_records_can_append_after_the_counted_prefix_is_sampled(self):
        with tempfile.TemporaryDirectory() as directory:
            cluster = NativeWithdrawalCluster(Path(directory))
            cluster.append_during_capture = True
            with (
                patch.object(runtime, "command", side_effect=cluster.command),
                patch.object(cli.probe, "allowed", return_value=False),
            ):
                cluster.bind_attempt()
                self.assertEqual(cluster.withdraw()["reason"], "closed-without-accepted-job")
                self.assertNotIn(cluster.observer, cluster.desired)

    def test_populated_audit_rechecks_the_original_prefix_on_withdrawal(self):
        for prefix_changed in (False, True):
            with (
                self.subTest(prefix_changed=prefix_changed),
                tempfile.TemporaryDirectory() as directory,
            ):
                cluster = NativeWithdrawalCluster(Path(directory))
                event = cluster.log[0]
                cluster.log.extend([event | {"userAgent": "ø" * 2048} for _ in range(300)])
                # Put the raw UTF-8 bytes of one character on opposite sides
                # of the transport boundary while retaining complete records.
                cluster.log[1]["userAgent"] = "x" + cluster.log[1]["userAgent"]
                with self.assertRaises(UnicodeDecodeError):
                    cluster.bytes()[: registered_audit.MAX_SLICE_BYTES].decode()
                with (
                    patch.object(runtime, "command", side_effect=cluster.command),
                    patch.object(cli.probe, "allowed", return_value=False),
                ):
                    cluster.bind_attempt()
                    if prefix_changed:
                        cluster.log[1]["userAgent"] = "x" + "é" * 2048
                        with self.assertRaisesRegex(
                            launch_gate.UnresolvedSubmission, "original launch interval"
                        ):
                            cluster.withdraw()
                        self.assertIn(cluster.observer, cluster.desired)
                    else:
                        receipt = cluster.withdraw()
                        self.assertEqual(receipt["reason"], "closed-without-accepted-job")
                        self.assertNotIn(cluster.observer, cluster.desired)

    def test_loss_of_both_stages_retains_the_observer(self):
        with tempfile.TemporaryDirectory() as directory:
            cluster = NativeWithdrawalCluster(Path(directory))
            with (
                patch.object(runtime, "command", side_effect=cluster.command),
                patch.object(cli.probe, "allowed", return_value=False),
                patch.object(withdrawal_audit, "time") as clock,
            ):
                clock.monotonic.side_effect = [0, 0, 6]
                cluster.bind_attempt()
                request = cluster.request(2, at="2026-12-03T22:28:20.200Z")
                cluster.complete(request, responseStatus={"code": 504})
                cluster.log[-2:] = []
                cluster.unwritten_events = 2
                with self.assertRaisesRegex(launch_gate.UnresolvedSubmission, "event count"):
                    cluster.withdraw()
                self.assertIn(cluster.observer, cluster.desired)

    def test_interrupted_admission_opening_keeps_observation_until_cutoff_and_audit(self):
        for marker in ("original-closed", "fixed-cutoff", "different-uid"):
            with self.subTest(marker=marker), tempfile.TemporaryDirectory() as directory:
                cluster = NativeWithdrawalCluster(Path(directory))
                if marker == "original-closed":
                    cluster.desired.update(cluster.documents(cutoff=None))
                    cluster.desired[cluster.observer]["metadata"].update(cluster.observer_stamp)
                elif marker == "different-uid":
                    key = ("ValidatingAdmissionPolicy", cluster.marker, None)
                    cluster.desired[key]["metadata"]["uid"] = UID
                with (
                    patch.object(runtime, "command", side_effect=cluster.command),
                    patch.object(cli.probe, "allowed", return_value=False),
                ):
                    cluster.bind_attempt(opening=True)
                    with (
                        patch.object(launch_gate, "utc_now", return_value="2026-12-03T22:28:21Z"),
                        self.assertRaises(launch_gate.UnresolvedSubmission),
                    ):
                        cluster.withdraw()
                    self.assertIn(cluster.observer, cluster.desired)
                    if marker == "different-uid":
                        with self.assertRaisesRegex(
                            launch_gate.UnresolvedSubmission, "original marker"
                        ):
                            cluster.withdraw()
                        self.assertIn(cluster.observer, cluster.desired)
                    else:
                        self.assertEqual(
                            cluster.withdraw()["reason"], "closed-without-accepted-job"
                        )
                        self.assertNotIn(cluster.observer, cluster.desired)

    def test_genuinely_unopened_audited_attempt_preserves_legacy_unused_withdrawal(self):
        with tempfile.TemporaryDirectory() as directory:
            cluster = NativeWithdrawalCluster(Path(directory))
            cluster.desired.update(cluster.documents(cutoff=None))
            cluster.desired[cluster.observer]["metadata"].update(cluster.observer_stamp)
            with (
                patch.object(runtime, "command", side_effect=cluster.command),
                patch.object(cli.probe, "allowed", return_value=False),
            ):
                cluster.bind_attempt(never_opened=True)
                self.assertNotIn("version", cluster.withdraw())
                self.assertNotIn(cluster.observer, cluster.desired)

    def test_a_pinned_terminal_job_cannot_bypass_inconclusive_audit(self):
        for condition, reason in (
            ("missing-source", "audit policy"),
            ("pending", "unresolved requests"),
            ("pre-cutoff", "cutoff has not passed"),
        ):
            with self.subTest(condition=condition), tempfile.TemporaryDirectory() as directory:
                cluster = NativeWithdrawalCluster(Path(directory))
                cluster.job = cluster.terminal_job()
                with (
                    patch.object(runtime, "command", side_effect=cluster.command),
                    patch.object(cli.probe, "allowed", return_value=False),
                ):
                    cluster.bind_attempt(job_uid=UID)
                    if condition == "missing-source":
                        assert cluster.target.delegation_audit_policy is not None
                        cluster.target.delegation_audit_policy.unlink()
                    elif condition == "pending":
                        cluster.request(2, at="2026-12-03T22:28:20.200Z")
                    clock = (
                        "2026-12-03T22:28:21Z"
                        if condition == "pre-cutoff"
                        else "2026-12-03T22:29:00Z"
                    )
                    with (
                        patch.object(launch_gate, "utc_now", return_value=clock),
                        self.assertRaisesRegex(launch_gate.UnresolvedSubmission, reason),
                    ):
                        cluster.withdraw()
                    self.assertIn(cluster.observer, cluster.desired)
                    self.assertEqual(json.loads(cluster.path.read_text())["jobUID"], UID)

    def test_outcome_survives_interruption_after_receipt_and_source_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            cluster = NativeWithdrawalCluster(Path(directory))
            with (
                patch.object(runtime, "command", side_effect=cluster.command),
                patch.object(cli.probe, "allowed", return_value=False),
            ):
                cluster.bind_attempt()
                cluster.interrupt = True
                with self.assertRaisesRegex(OSError, "interrupted"):
                    cluster.withdraw()
                disposition = json.loads(cluster.path.read_text())
                self.assertEqual(disposition["reason"], "closed-without-accepted-job")
                self.assertEqual(disposition["lastCompletedPhase"], "execution-rechecked")
                self.assertIn(cluster.observer, cluster.desired)
                cluster.process_start = "1770000001"
                receipt = cluster.withdraw()
                self.assertEqual(receipt["version"], 2)
                self.assertEqual(receipt["auditInterval"], disposition["auditInterval"])
                self.assertNotIn(cluster.observer, cluster.desired)
                self.assertEqual(cluster.withdraw(), receipt)
                self.assertEqual(cluster.writes, ["closed-without-accepted-job"])

    def test_receipt_freezes_at_canary_and_its_private_capture_excludes_payloads(self):
        with tempfile.TemporaryDirectory() as directory:
            cluster = NativeWithdrawalCluster(Path(directory))
            with (
                patch.object(runtime, "command", side_effect=cluster.command),
                patch.object(cli.probe, "allowed", return_value=False),
            ):
                cluster.bind_attempt()
                request = cluster.request(2, at="2026-12-03T22:28:24.000Z")
                cluster.complete(
                    request,
                    requestObject={"spec": {"env": ["private-synthetic-job-input"]}},
                    **rejection(cluster.marker, "private-synthetic-error-text"),
                )
                cluster.canary_tail = True
                receipt = cluster.withdraw()
                capture = withdrawal_audit.proof_capture(cluster.target, cluster.operation)
                projected = capture.read_bytes()
                self.assertNotIn(b"private-synthetic-job-input", projected)
                self.assertNotIn(b"private-synthetic-error-text", projected)
                self.assertNotIn(str(UUID(int=42)).encode(), projected)
                manifest = json.loads(capture.with_suffix(".json").read_text())
                original = "".join(json.dumps(item) + "\n" for item in cluster.log[:-2]).encode()
                self.assertEqual(
                    manifest["nativeLogDigest"], "sha256:" + hashlib.sha256(original).hexdigest()
                )
                self.assertEqual(manifest["nativeLogEndByte"], len(original))
                self.assertEqual(receipt["auditInterval"]["endUtc"], "2026-12-03T22:28:40.050Z")

    def test_retry_rechecks_both_private_proof_files_before_observer_release(self):
        for suffix in (".json", ".jsonl"):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as directory:
                cluster = NativeWithdrawalCluster(Path(directory))
                with (
                    patch.object(runtime, "command", side_effect=cluster.command),
                    patch.object(cli.probe, "allowed", return_value=False),
                ):
                    cluster.bind_attempt()
                    cluster.interrupt = True
                    with self.assertRaisesRegex(OSError, "interrupted"):
                        cluster.withdraw()
                    capture = withdrawal_audit.proof_capture(cluster.target, cluster.operation)
                    artifact = capture.with_suffix(suffix)
                    original = artifact.read_bytes()
                    artifact.write_bytes(
                        original.replace(b"nativeLogDigest", b"unreviewedDigest")
                        if suffix == ".json"
                        else original + b"\n"
                    )
                    with self.assertRaisesRegex(ValueError, "original audit proof"):
                        cluster.withdraw()
                    self.assertIn(cluster.observer, cluster.desired)
                    artifact.write_bytes(original)
                    self.assertEqual(cluster.withdraw()["outcome"], "withdrawn")

    def test_unmatched_and_ambiguous_stages_or_changed_audit_source_retain_the_observer(self):
        for case in ("in-flight", "504", "rotation", "restart", "gap", "duplicate"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                cluster = NativeWithdrawalCluster(Path(directory))
                with (
                    patch.object(runtime, "command", side_effect=cluster.command),
                    patch.object(cli.probe, "allowed", return_value=False),
                ):
                    cluster.bind_attempt()
                    if case == "in-flight":
                        cluster.request(2, at="2026-12-03T22:28:20.200Z")
                    elif case == "504":
                        pending = cluster.request(2)
                        cluster.complete(pending, responseStatus={"code": 504})
                    elif case == "rotation":
                        cluster.file_id = "13:17"
                    elif case == "restart":
                        cluster.process_start = "1770000001"
                    elif case == "gap":
                        cluster.log[0]["requestURI"] = "/livez"
                    elif case == "duplicate":
                        pending = cluster.request(2)
                        cluster.log.append(pending)
                    with self.assertRaises(launch_gate.UnresolvedSubmission):
                        cluster.withdraw()
                    self.assertIn(cluster.observer, cluster.desired)
                    self.assertNotIn("version", json.loads(cluster.path.read_text()))

    def test_incomplete_audit_does_not_adopt_a_same_name_live_job(self):
        with tempfile.TemporaryDirectory() as directory:
            cluster = NativeWithdrawalCluster(Path(directory))
            with (
                patch.object(runtime, "command", side_effect=cluster.command),
                patch.object(cli.probe, "allowed", return_value=False),
            ):
                cluster.bind_attempt()
                cluster.request(2, at="2026-12-03T22:28:20.200Z")
                cluster.job = {"metadata": {"uid": UID}}
                with self.assertRaisesRegex(
                    launch_gate.UnresolvedSubmission, "unresolved requests"
                ):
                    cluster.withdraw()
                self.assertIn(cluster.observer, cluster.desired)
                self.assertIsNone(json.loads(cluster.path.read_text())["jobUID"])

    def test_patch_response_for_another_job_conflicts_with_the_named_request(self):
        with tempfile.TemporaryDirectory() as directory:
            cluster = NativeWithdrawalCluster(Path(directory))
            with (
                patch.object(runtime, "command", side_effect=cluster.command),
                patch.object(cli.probe, "allowed", return_value=False),
            ):
                cluster.bind_attempt()
                request = cluster.request(
                    3, verb="patch", path=cluster.api + "/" + cluster.operation.name
                )
                cluster.complete(
                    request,
                    responseStatus={"code": 201},
                    responseObject={
                        "kind": "Job",
                        "apiVersion": "batch/v1",
                        "metadata": {
                            "namespace": cluster.operation.namespace,
                            "name": "different-job",
                            "uid": UID,
                        },
                    },
                )
                with self.assertRaisesRegex(
                    launch_gate.UnresolvedSubmission, "conflicting response name"
                ):
                    cluster.withdraw()
                self.assertIn(cluster.observer, cluster.desired)

    def test_late_acceptance_from_impersonated_apply_keeps_uid_after_job_disappears(self):
        with tempfile.TemporaryDirectory() as directory:
            cluster = NativeWithdrawalCluster(Path(directory))
            with (
                patch.object(runtime, "command", side_effect=cluster.command),
                patch.object(cli.probe, "allowed", return_value=False),
            ):
                cluster.bind_attempt()
                request = cluster.request(
                    3,
                    at="2026-12-03T22:28:20.200Z",
                    verb="patch",
                    path=cluster.api + "/" + cluster.operation.name,
                    actor="original-owner",
                )
                cluster.complete(
                    request,
                    stageTimestamp="2026-12-03T22:28:26.100Z",
                    impersonatedUser={"username": cluster.actor},
                    responseStatus={"code": 201},
                    responseObject={
                        "kind": "Job",
                        "apiVersion": "batch/v1",
                        "metadata": {
                            "namespace": cluster.operation.namespace,
                            "name": cluster.operation.name,
                            "uid": UID,
                        },
                    },
                )
                with self.assertRaisesRegex(launch_gate.UnresolvedSubmission, UID):
                    cluster.withdraw()
                self.assertEqual(json.loads(cluster.path.read_text())["jobUID"], UID)
                self.assertIn(cluster.observer, cluster.desired)

    def test_archived_late_denial_does_not_poison_a_fresh_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            cluster = NativeWithdrawalCluster(Path(directory))
            with (
                patch.object(runtime, "command", side_effect=cluster.command),
                patch.object(cli.probe, "allowed", return_value=False),
            ):
                cluster.bind_attempt()
                cluster.add_archived_denial()
                receipt = cluster.withdraw()
                self.assertEqual(receipt["reason"], "closed-without-accepted-job")
                self.assertNotIn(cluster.observer, cluster.desired)
