"""Drive both installed and reviewed witnesses through synthetic native I/O."""

import base64
import hashlib
import json
import unittest
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from scripts.providers.local_kind import registered_audit as adapter
from src.k8s_infrastructure_qualification import registered_audit
from tests import test_registered_audit as fixture


class WitnessTest(unittest.TestCase):
    api = registered_audit

    def setUp(self):
        self.target = fixture.RegisteredAuditTest().target(self.enterContext(TemporaryDirectory()))
        self.policy = fixture.policy_file(self.target.directory)
        self.node = "a" * 64
        self.log = b"prefix\n"
        self.data = fixture.native_capture()
        self.identity = "1:123"
        self.flags = sorted(adapter.AUDIT_FLAGS)
        self.calls = []
        self.delete = Mock()
        self.metrics = iter((1, 23))
        self.runtime = Mock()
        self.runtime.incarnation.return_value = self.target.expected_uid
        self.runtime.deadline = adapter.runtime.deadline
        self.runtime.command.side_effect = self.docker
        self.source = self.api.NativeSource(
            self.runtime, adapter.source.client, self.get, adapter.write_receipt
        )
        self.witness = self.api.Witness(
            self.source,
            self.kube,
            adapter.resource,
            adapter.binding,
            self.create,
            self.delete,
            lambda client, *args: client,
            adapter.CommandFailure,
            adapter.LABEL,
            adapter.PROBE_IMAGE,
        )
        self.capture = self.target.directory / "native-audit.jsonl"

    def docker(self, target, args):
        self.assertEqual(args[:3], ["docker", "--host", self.target.docker_host])
        if args[3] == "inspect":
            return json.dumps(
                [
                    {
                        "Name": "/" + args[-1],
                        "Id": self.node,
                        "State": {"Running": True},
                        "Config": {
                            "Labels": {
                                "io.x-k8s.kind.cluster": target.name,
                                "io.x-k8s.kind.role": "control-plane",
                            }
                        },
                    }
                ]
            )
        self.assertEqual(args[3:5], ["exec", self.node])
        if args[5] == "sha256sum":
            return hashlib.sha256(self.policy.read_bytes()).hexdigest() + "  " + adapter.POLICY_FILE
        if args[5] == "sh":
            return f"audit.log {self.identity} {len(self.log)} 0 600"
        self.assertEqual(args[5], "bash")
        self.assertEqual(args[-3], adapter.AUDIT_FILE)
        offset, count = map(int, args[-2:])
        return base64.b64encode(self.log[offset : offset + count]).decode()

    def get(self, target, namespace, kind, name):
        if kind == "pod":
            return {
                "metadata": {"uid": fixture.UID},
                "spec": {
                    "nodeName": target.name + "-control-plane",
                    "containers": [{"name": "kube-apiserver", "command": self.flags}],
                },
            }
        if kind == "job":
            return {"metadata": {"uid": fixture.UID}}
        return {}

    def create(self, target, item):
        item["metadata"]["uid"] = fixture.UID
        return item

    def kube(self, target, args, documents=None, *, request_timeout=30, input_data=None):
        if args[-1] == "/metrics":
            return (
                f"apiserver_audit_event_total {next(self.metrics)}\nprocess_start_time_seconds 1\n"
            )
        if "--raw" not in args:
            return ""
        self.assertEqual(request_timeout, 5)
        self.calls.append(args[2])
        if input_data:
            obj = json.loads(input_data)
            if obj["kind"] == "ConfigMap":
                raise adapter.CommandFailure("denied", denial=("authorization", "forbidden"))
            self.assertTrue(obj["spec"]["suspend"])
        if len(self.calls) == 11:
            self.log += self.data
        return json.dumps({"metadata": {"uid": fixture.UID}})

    def qualify(self):
        return self.witness.qualify(self.target, self.policy)

    def test_round_trip(self):
        proof = self.qualify()
        self.assertEqual(
            self.calls[3:],
            [
                uri
                for case in ("normal", "recovery")
                for _, uri in fixture.SCOPE.window(case, fixture.UID)
            ],
        )
        self.assertEqual(proof["nativeLog"]["startByte"], 7)
        self.assertEqual(proof["nativeLog"]["endByte"], len(self.log))
        self.assertNotIn("requestObject", json.dumps(proof))
        self.assertEqual(self.capture.read_bytes(), self.data)
        self.assertEqual(self.capture.stat().st_mode & 0o777, 0o600)
        self.delete.assert_called_once()
        destination = Path(self.enterContext(TemporaryDirectory()))
        self.api.collect(self.source, self.target, self.policy, proof, destination)
        self.assertEqual((destination / self.capture.name).read_bytes(), self.data)
        for change in (
            {"nativeLog": None},
            {"scope": {}},
            {"jobCreate": {"jobUid": fixture.UID}},
            {"body": "private"},
        ):
            with self.assertRaises(ValueError):
                self.api.collect(self.source, self.target, self.policy, proof | change, destination)
        with (
            patch.object(
                self.api.NativeSource,
                "check_apiserver",
                side_effect=[fixture.UID, self.target.expected_uid],
            ),
            self.assertRaisesRegex(ValueError, "server identity"),
        ):
            self.api.collect(self.source, self.target, self.policy, proof, destination)

    def test_rotation_during_capture(self):
        snapshots = iter(("1:123", "1:124"))

        def rotate(target, args):
            if args[5] == "sh":
                self.identity = next(snapshots)
            return self.docker(target, args)

        self.runtime.command.side_effect = rotate
        with self.assertRaisesRegex(ValueError, "rotated"):
            self.qualify()
        self.delete.assert_called_once()
        self.assertFalse(self.capture.exists())

    def test_missing_completion_expires_without_publication(self):
        self.data = fixture.native_capture("missing completion")
        with (
            patch("time.monotonic", side_effect=[0, 0, 6]),
            patch.object(self.runtime, "deadline", return_value=nullcontext()),
            patch("time.sleep"),
            self.assertRaisesRegex(ValueError, "matching stages"),
        ):
            self.qualify()
        self.assertFalse(self.capture.exists())

    def test_source_mismatch_and_loss(self):
        self.flags.append(self.flags[0])
        with self.assertRaisesRegex(ValueError, "settings"):
            self.qualify()
        self.flags.pop()
        self.metrics = iter((1, 1))
        with self.assertRaisesRegex(ValueError, "completeness"):
            self.qualify()
        self.assertFalse(self.capture.exists())

    def test_source_bounds_and_modes(self):
        bound = adapter.MAX_SLICE_BYTES
        for offset, count in ((-1, 1), (0, bound + 1), (adapter.MAX_LOG_BYTES, 1), (0, 9)):
            with self.assertRaises(ValueError):
                self.source.read_range(self.target, self.node, offset, count)
        for inventory in ("", "bad", "audit.log 1:2 3 0 644", "audit-1.log 1:2 3 0 600"):
            self.runtime.command.side_effect = None
            self.runtime.command.return_value = inventory
            with self.assertRaises(ValueError):
                self.source.log_snapshot(self.target, self.node)
        self.capture.write_bytes(b"x" * bound)
        self.capture.chmod(0o600)
        for limit in (bound, bound + 1):
            self.assertEqual(len(self.api.compat.read_private(self.capture, limit)), bound)
        with self.assertRaises(ValueError):
            self.api.compat.read_private(self.capture, bound - 1)
        self.capture.chmod(0o644)
        with self.assertRaises(ValueError):
            self.api.compat.read_private(self.capture, bound)

    def test_cleanup_refuses_replaced_cluster(self):
        self.runtime.incarnation.side_effect = [self.target.expected_uid, "replacement"]
        self.log = b"partial"
        with self.assertRaisesRegex(ValueError, "original cluster"):
            self.qualify()
        self.delete.assert_not_called()

    def test_unverified_source_never_starts_fixtures(self):
        self.runtime.incarnation.return_value = "different"
        with self.assertRaisesRegex(ValueError, "target identity"):
            self.qualify()
        self.runtime.incarnation.return_value = self.target.expected_uid
        with self.assertRaisesRegex(ValueError, "plane identity changed"):
            self.source.check_apiserver(self.target, "b" * 64, "f" * 64)
        with self.assertRaisesRegex(ValueError, "policy differs"):
            self.source.check_apiserver(self.target, self.node, "f" * 64)
        self.node = "unrecognized"
        with self.assertRaisesRegex(ValueError, "Docker identity"):
            self.qualify()
        self.assertFalse(self.calls)

    def test_namespace_refusal_preserves_unowned_resources(self):
        with self.assertRaisesRegex(ValueError, "vacant"):
            replace(
                self.witness,
                source=replace(
                    self.source,
                    get=lambda *args: (
                        {"occupied": True} if args[2] == "namespace" else self.get(*args)
                    ),
                ),
            ).qualify(self.target, self.policy)
        for create in (
            Mock(side_effect=ValueError),
            Mock(return_value={"metadata": {"uid": "bad"}}),
        ):
            with self.assertRaisesRegex(ValueError, "approved identity"):
                replace(self.witness, create_identified=create).qualify(self.target, self.policy)
        self.delete.assert_not_called()

    def test_denial_and_job_uid_must_be_observed(self):
        for failure, reason in (
            ("job", "independent live"),
            ("allowed", "Unexpected write"),
            ("unknown", "unclassified"),
            ("read", "different Job"),
        ):

            def kube(
                target, args, documents=None, *, request_timeout=30, input_data=None, case=failure
            ):
                if input_data and json.loads(input_data)["kind"] == "ConfigMap":
                    if case == "allowed":
                        return "{}"
                    if case == "unknown":
                        raise adapter.CommandFailure("unclassified")
                if (case == "job" and input_data) or (
                    case == "read" and args[-1].endswith("/neutral-audit-job")
                ):
                    return '{"metadata":{}}'
                return self.kube(
                    target, args, documents, request_timeout=request_timeout, input_data=input_data
                )

            self.metrics = iter((1, 23))
            with self.assertRaisesRegex(ValueError, reason):
                replace(self.witness, kube=kube).qualify(self.target, self.policy)
        self.assertFalse(self.capture.exists())
