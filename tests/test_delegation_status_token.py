"""Exercise the neutral status credential through the prepared process boundary."""

import base64
import json
import socket
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import bootstrap_failure as failure
from scripts.kube.objects import reference
from scripts.local_kind import CommandFailure
from scripts.providers.local_kind import registered_audit, runtime
from scripts.providers.local_kind.minimal_demo.delegation import cli, probe, status_token
from scripts.providers.local_kind.profile import RegisteredKindTarget


class StatusCustodyTests(unittest.TestCase):
    def test_only_the_reviewed_process_and_attempt_receive_one_delivery(self):
        credential = b"synthetic-token-for-custody-test"
        with status_token.prepare_recipient("sha256:" + "a" * 64) as recipient:
            self.assertTrue(recipient.prove_unauthorized_process(credential))
            actual = recipient.deliver(credential)
            self.assertTrue(recipient.retire())
        self.assertTrue(actual["wrongAttemptDenied"])
        self.assertTrue(actual["credentialReceived"])
        self.assertNotIn(credential.decode(), str(actual))

    def test_delivery_timeout_is_classified_separately_from_failed_authentication(self):
        channel = Mock(spec=socket.socket)
        recipient = status_token.StatusRecipient("sha256:" + "a" * 64, channel, Mock(pid=73))
        channel.recvmsg.side_effect = TimeoutError
        with self.assertRaises((TimeoutError, CommandFailure)) as failed:
            recipient.deliver(b"synthetic-token-for-custody-test")
        self.assertEqual(failure.evidence(failed.exception, "delivery")["category"], "timeout")
        channel.recvmsg.side_effect = None
        channel.recvmsg.return_value = (b"", [], 0, None)
        with self.assertRaisesRegex(ValueError, "did not authenticate"):
            recipient.deliver(b"synthetic-token-for-custody-test")

    def test_custody_is_unavailable_without_a_delivered_credential(self):
        with status_token.prepare_recipient("sha256:" + "f" * 64) as recipient:
            with self.assertRaisesRegex(ValueError, "No credential was delivered"):
                recipient.retire()


class StatusIssuanceTests(unittest.TestCase):
    def setUp(self):
        self.fixtures = {}
        self.receipt = {}
        self.deletions = []
        self.uid_checks = []

    def qualify(
        self,
        *,
        denial_error=None,
        delete_error=None,
        delete_fixture="status-issuance",
        replace_binding=False,
        changed_cluster=False,
        signed_delay=0,
        request_elapsed=0,
        signed_lifetime=600,
        review_elapsed=0,
        exhaust_deadline=False,
    ):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            target = RegisteredKindTarget(
                "qual-review",
                "status-proof",
                registration="provider/status-proof",
                kube_system_uid="cluster-uid",
                evidence=path,
                kubeconfig=path / "provider",
                provider_revision="a" * 40,
            )
            fixtures = self.fixtures
            calls = []
            now = 1_796_083_200
            elapsed = 0
            monotonic = 0
            encoded = (
                base64.urlsafe_b64encode(
                    json.dumps(
                        {
                            "iss": "https://kubernetes.default.svc.cluster.local",
                            "sub": "system:serviceaccount:qual-review-demo-status-proof:status-client",
                            "aud": "urn:k8s-infrastructure:qualification:status",
                            "iat": now + signed_delay,
                            "exp": now + signed_delay + signed_lifetime,
                            "kubernetes.io": {
                                "namespace": "qual-review-demo-status-proof",
                                "serviceaccount": {
                                    "name": "status-client",
                                    "uid": "status-client-uid",
                                },
                                "secret": {
                                    "name": "status-retirement",
                                    "uid": "status-retirement-uid",
                                },
                            },
                        }
                    ).encode()
                )
                .rstrip(b"=")
                .decode()
            )
            credential = "header." + encoded + ".signature"

            def created(_target, document):
                if document["kind"].startswith("ClusterRole"):
                    self.assertEqual(document["apiVersion"], "rbac.authorization.k8s.io/v1")
                if document["kind"] == "Role":
                    self.assertEqual(
                        document["rules"],
                        [
                            {
                                "apiGroups": [""],
                                "resources": ["serviceaccounts/token"],
                                "resourceNames": ["status-client"],
                                "verbs": ["create"],
                            }
                        ],
                    )
                reference = document["metadata"]["name"]
                actual = deepcopy(document)
                actual["metadata"]["uid"] = reference + "-uid"
                fixtures[reference] = actual
                return actual

            def deleted(_target, item):
                self.assertEqual(item["metadata"]["uid"], item["metadata"]["name"] + "-uid")
                name = item["metadata"]["name"]
                self.deletions.append(name)
                if name == delete_fixture and delete_error is not None:
                    raise delete_error
                fixtures.pop(name)

            def token_client(parent, _namespace, _account, private_config):
                return replace(parent, kubeconfig=private_config)

            def kube(client, args, *, input_data=None, request_timeout=30):
                nonlocal elapsed, monotonic
                runtime.remaining_timeout(5)
                if args[:3] == ["get", "namespace", "kube-system"]:
                    uid = "replacement-cluster" if changed_cluster and calls else "cluster-uid"
                    return json.dumps({"metadata": {"uid": uid}})
                if args[0] == "get" and "--ignore-not-found" in args:
                    name = args[2]
                    self.uid_checks.append(name)
                    return fixtures.get(name, {}).get("metadata", {}).get("uid", "")
                if args[:2] == ["wait", "--for=delete"]:
                    return ""
                if args[:3] == ["get", "serviceaccount", "status-client"]:
                    return json.dumps(fixtures["status-client"])
                assert input_data is not None
                body = json.loads(input_data)
                actor = client.path("kubeconfig").name
                endpoint = args[2]
                calls.append((actor, endpoint, body))
                if endpoint.endswith("/token"):
                    if actor == "status-unapproved" and denial_error is not None:
                        if exhaust_deadline:
                            monotonic = 60
                        if replace_binding:
                            fixtures["status-issuance"] = deepcopy(fixtures["status-issuance"])
                            fixtures["status-issuance"]["metadata"]["uid"] = "replacement-uid"
                        raise denial_error
                    if (
                        actor != "status-issuer"
                        or "/status-client/" not in endpoint
                        or "status-issuance" not in fixtures
                    ):
                        raise CommandFailure("forbidden", denial=("authorization", "forbidden"))
                    elapsed = request_elapsed
                    return json.dumps(
                        {
                            **body,
                            "metadata": {
                                **body["metadata"],
                                "creationTimestamp": datetime.fromtimestamp(now, UTC).isoformat(),
                            },
                            "status": {
                                "token": credential,
                                "expirationTimestamp": datetime.fromtimestamp(
                                    now + 600, UTC
                                ).isoformat(),
                            },
                        }
                    )
                self.assertEqual(actor, "status-witness")
                self.assertEqual(body["spec"]["token"], credential)
                if body["spec"]["audiences"] != ["urn:k8s-infrastructure:qualification:status"]:
                    elapsed = max(elapsed, review_elapsed)
                    return json.dumps(
                        {
                            **body,
                            "status": {
                                "authenticated": False,
                                "error": "token audiences differ",
                            },
                        }
                    )
                if "status-retirement" not in fixtures:
                    return json.dumps(
                        {
                            **body,
                            "status": {
                                "authenticated": False,
                                "error": "service account token has been invalidated",
                            },
                        }
                    )
                return json.dumps(
                    {
                        **body,
                        "status": {
                            "authenticated": True,
                            "audiences": ["urn:k8s-infrastructure:qualification:status"],
                            "user": {
                                "username": "system:serviceaccount:qual-review-demo-status-proof:status-client",
                                "uid": "status-client-uid",
                            },
                        },
                    }
                )

            receipt = self.receipt
            with (
                patch.object(status_token, "create_identified", side_effect=created),
                patch.object(status_token, "uid_delete", side_effect=deleted),
                patch.object(status_token, "kube", side_effect=kube),
                patch.object(probe, "_token_client", side_effect=token_client),
                patch.object(probe, "_authenticate"),
                patch.object(status_token, "datetime", wraps=datetime) as clock,
                patch.object(runtime.time, "monotonic", side_effect=lambda: monotonic),
                runtime.deadline(60),
            ):
                clock.now.side_effect = lambda _tz: datetime.fromtimestamp(now + elapsed, UTC)
                status_token.qualify(target, "sha256:" + "a" * 64, receipt, Mock())
            return receipt, calls, credential

    def test_scoped_issuance_and_review_use_distinct_direct_identities(self):
        receipt, calls, credential = self.qualify()
        self.assertEqual(receipt["qualification"], "incomplete")
        self.assertFalse(receipt["installedEligible"])
        self.assertTrue(receipt["neutralFixtureVerified"])
        self.assertTrue(receipt["retirement"]["issuanceDenied"])
        self.assertTrue(receipt["retirement"]["credentialRejected"])
        self.assertTrue(receipt["retirement"]["deliveryUnavailable"])
        self.assertEqual(self.fixtures, {})
        self.assertEqual(self.deletions, self.uid_checks)
        self.assertNotIn(credential, json.dumps(receipt))
        allowed = [
            body for who, uri, body in calls if who == "status-issuer" and "/status-client/" in uri
        ]
        self.assertEqual(allowed[0]["metadata"]["uid"], "status-client-uid")
        self.assertEqual(allowed[0]["spec"]["expirationSeconds"], 600)
        self.assertEqual(allowed[0]["spec"]["boundObjectRef"]["uid"], "status-retirement-uid")

    def test_non_forbidden_issuance_failures_keep_the_native_error(self):
        for error in (
            CommandFailure("synthetic transport timeout", timed_out=True),
            CommandFailure("synthetic dependency error", exit_code=17),
        ):
            with self.subTest(error=error):
                with self.assertRaises(CommandFailure) as failed:
                    self.qualify(denial_error=error)
                self.assertIs(failed.exception, error)
                self.assertEqual(self.fixtures, {})

    def test_api_admission_delay_inside_the_request_is_accepted(self):
        receipt, _, _ = self.qualify(signed_delay=3, request_elapsed=4)
        self.assertTrue(receipt["neutralFixtureVerified"])
        expiry = receipt["verification"]
        self.assertEqual(expiry["reportedExpiration"], "2026-12-01T00:10:00+00:00")
        self.assertEqual(expiry["effectiveExpiration"], "2026-12-01T00:10:03+00:00")

    def test_rejects_signed_time_outside_request_or_lifetime_above_review(self):
        for inputs in (
            {"signed_delay": -1},
            {"signed_delay": 4, "request_elapsed": 3},
            {"signed_lifetime": 601},
        ):
            with self.subTest(inputs=inputs):
                with self.assertRaisesRegex(ValueError, "expiry differs from review"):
                    self.qualify(**inputs)
                self.assertNotIn("delivery", self.receipt)
                self.assertEqual(self.fixtures, {})

    def test_delivery_expires_at_the_earlier_deadline(self):
        for signed_lifetime, review_elapsed in ((600, 600), (594, 597)):
            with self.subTest(signed_lifetime=signed_lifetime):
                with self.assertRaisesRegex(ValueError, "expired before private delivery"):
                    self.qualify(
                        signed_delay=3,
                        request_elapsed=4,
                        signed_lifetime=signed_lifetime,
                        review_elapsed=review_elapsed,
                    )
                self.assertNotIn("delivery", self.receipt)
                self.assertEqual(self.fixtures, {})

    def test_successful_delivery_does_not_pass_when_cleanup_is_incomplete(self):
        witness = "qual-review-demo-status-proof-witness"
        with self.assertRaisesRegex(ValueError, "fixture withdrawal is incomplete"):
            self.qualify(delete_fixture=witness, delete_error=CommandFailure("dependency error"))
        self.assertTrue(self.receipt["retirement"]["credentialRejected"])
        self.assertFalse(self.receipt["neutralFixtureVerified"])
        self.assertFalse(self.receipt["fixturesRemoved"])
        self.assertEqual(self.receipt["cleanup"]["unconfirmedUIDs"], [witness + "-uid"])

    def test_cleanup_attempts_independent_revocations_after_failure_and_deadline(self):
        initiating = CommandFailure("synthetic private timeout", timed_out=True)
        cleanup_error = CommandFailure("synthetic private delete failure", exit_code=17)
        with self.assertRaises(CommandFailure) as failed:
            self.qualify(denial_error=initiating, delete_error=cleanup_error, exhaust_deadline=True)
        self.assertIs(failed.exception, initiating)
        self.assertEqual(
            self.deletions[:3],
            [
                "status-issuance",
                "status-retirement",
                "qual-review-demo-status-proof-witness",
            ],
        )
        self.assertFalse(self.receipt["fixturesRemoved"])
        self.assertEqual(self.receipt["failure"]["category"], "timeout")
        cleanup = self.receipt["cleanup"]
        self.assertIn("status-issuance-uid", cleanup["unconfirmedUIDs"])
        self.assertEqual(cleanup["outcomes"]["status-issuance"]["failure"]["exitCode"], 17)
        self.assertNotIn("synthetic private", json.dumps(self.receipt))
        self.assertEqual(set(self.fixtures), {"status-issuance", "qual-review-demo-status-proof"})

    def test_cleanup_refuses_replaced_binding_without_cascading_namespace_deletion(self):
        with self.assertRaises(CommandFailure):
            self.qualify(denial_error=CommandFailure("dependency failure"), replace_binding=True)
        self.assertIn("status-issuance", self.uid_checks)
        self.assertNotIn("status-issuance", self.deletions)
        self.assertIn("status-retirement", self.deletions)
        self.assertIn("qual-review-demo-status-proof-witness", self.deletions)
        self.assertNotIn("qual-review-demo-status-proof", self.deletions)
        self.assertEqual(self.fixtures["status-issuance"]["metadata"]["uid"], "replacement-uid")
        self.assertEqual(
            self.receipt["cleanup"]["outcomes"]["status-issuance"]["failure"]["category"],
            "identity-mismatch",
        )

    def test_cleanup_stops_when_the_live_target_changes(self):
        initiating = CommandFailure("synthetic status failure")
        with self.assertRaises(CommandFailure) as failed:
            self.qualify(denial_error=initiating, changed_cluster=True)
        self.assertIs(failed.exception, initiating)
        self.assertEqual(self.deletions, [])
        self.assertEqual(self.receipt["cleanup"]["stop"]["category"], "identity-mismatch")
        self.assertIn("status-retirement-uid", self.receipt["cleanup"]["unconfirmedUIDs"])

    def test_cancelled_preparation_retains_the_exact_fixture_uids_without_mutation(self):
        with self.assertRaises(KeyboardInterrupt):
            self.qualify(denial_error=KeyboardInterrupt())
        self.assertEqual(self.deletions, [])
        self.assertEqual(self.receipt["cleanup"]["stop"]["category"], "cancelled")
        self.assertIn("status-retirement-uid", self.receipt["cleanup"]["unconfirmedUIDs"])


class RegisteredStatusPreparationTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = RegisteredKindTarget(
            "qual-review",
            "status-proof",
            registration="provider/status-proof",
            kube_system_uid="cluster-uid",
            evidence=directory,
            kubeconfig=Path("/fixture/provider"),
            provider_revision="a" * 40,
        )
        self.audit = Path("/fixture/audit"), "audit-digest", "unix:///fixture/docker", 18443
        self.storage = cli.database_assets.storage_class(self.target)

    def test_audits_the_same_attempt_before_the_launch_gate(self):
        completed = []
        elapsed = 0

        def audit(_target, _policy, _digest, attempt, receipt, publish):
            receipt.update(review={"operationDigest": attempt}, audit={})
            completed.append(("audited", attempt))
            publish("status-audited")

        def gate(_target, operation, other_attempts, _configure, _withdraw):
            nonlocal elapsed
            self.assertEqual(operation.launch_window_seconds, 120)
            self.assertEqual([a.launch_window_seconds for a in other_attempts], [120, 120])
            self.assertEqual(completed, [("audited", operation.digest)])
            # The live run reached delayed readiness after more than eight minutes.
            elapsed = 498
            self.assertEqual(runtime.remaining_timeout(120), 120)
            return {"normal": {"jobUID": "original-job-uid"}}

        with (
            patch.object(runtime.time, "monotonic", side_effect=lambda: elapsed),
            patch.object(
                cli.database_runtime,
                "inventory",
                return_value={
                    reference(self.storage): self.storage,
                },
            ),
            patch.object(cli.minimal_network, "reserve_receipt"),
            patch.object(cli.minimal_network, "save_receipt"),
            patch.object(cli, "install_group") as install,
            patch.object(probe, "create"),
            patch.object(cli, "configure_recorded"),
            patch.object(cli, "verify_attempt_observer"),
            patch.object(registered_audit, "qualify_status", side_effect=audit),
            patch.object(probe, "prove_launch_gate", side_effect=gate),
            patch.object(cli, "inspect"),
            patch.object(cli, "kube", return_value='{"metadata":{"uid":"cluster-uid"}}'),
        ):
            receipt = cli.qualify_registered(self.target, "cluster-uid", audit_inputs=self.audit)
        self.assertNotIn(self.storage, install.call_args.args[1])
        self.assertEqual(
            receipt["statusCredential"]["review"]["operationDigest"],
            receipt["launchGate"]["operationDigest"],
        )

    def test_refuses_unreviewed_storage_settings_before_any_write(self):
        for drift in (
            {"metadata": {"annotations": {"storageclass.kubernetes.io/is-default-class": "true"}}},
            {
                "metadata": {
                    "annotations": {
                        "storageclass.beta.kubernetes.io/is-default-class": "true",
                    }
                }
            },
            {"parameters": {"extra": "setting"}},
            {"mountOptions": ["discard"]},
            {"allowedTopologies": [{"matchLabelExpressions": []}]},
        ):
            with (
                self.subTest(drift=drift),
                patch.object(
                    cli.database_runtime,
                    "inventory",
                    return_value={
                        reference(self.storage): {**self.storage, **drift},
                    },
                ),
                patch.object(
                    cli.minimal_network,
                    "reserve_receipt",
                    side_effect=AssertionError("StorageClass drift reached a write"),
                ) as reserve,
                patch.object(cli, "install_group") as install,
            ):
                with self.assertRaisesRegex(ValueError, "placement options differ"):
                    cli.qualify_registered(self.target, "cluster-uid", audit_inputs=self.audit)
                reserve.assert_not_called()
                install.assert_not_called()
