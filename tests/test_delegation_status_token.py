"""Exercise the neutral status credential through the prepared process boundary."""

import base64
import json
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.local_kind import CommandFailure
from scripts.providers.local_kind.minimal_demo.delegation import probe, status_token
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

    def test_custody_is_unavailable_without_a_delivered_credential(self):
        with status_token.prepare_recipient("sha256:" + "f" * 64) as recipient:
            with self.assertRaisesRegex(ValueError, "No credential was delivered"):
                recipient.retire()


class StatusIssuanceTests(unittest.TestCase):
    def test_scoped_issuance_and_review_use_distinct_direct_identities(self):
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
            fixtures = {}
            calls = []
            now = 1_796_083_200
            encoded = (
                base64.urlsafe_b64encode(
                    json.dumps(
                        {
                            "iss": "https://kubernetes.default.svc.cluster.local",
                            "sub": "system:serviceaccount:qual-review-demo-status-proof:status-client",
                            "aud": "urn:k8s-infrastructure:qualification:status",
                            "iat": now,
                            "exp": now + 600,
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
                fixtures.pop(item["metadata"]["name"])

            def token_client(parent, _namespace, _account, private_config):
                return replace(parent, kubeconfig=private_config)

            def kube(client, args, *, input_data=None, request_timeout=30):
                if args[:2] == ["get", "namespace"]:
                    return '{"metadata":{"uid":"cluster-uid"}}'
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
                    if (
                        actor != "status-issuer"
                        or "/status-client/" not in endpoint
                        or "status-issuance" not in fixtures
                    ):
                        raise CommandFailure("forbidden", denial=("authorization", "forbidden"))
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

            receipt = {}
            with (
                patch.object(status_token, "create_identified", side_effect=created),
                patch.object(status_token, "uid_delete", side_effect=deleted),
                patch.object(status_token, "kube", side_effect=kube),
                patch.object(probe, "_token_client", side_effect=token_client),
                patch.object(probe, "_authenticate"),
                patch.object(status_token, "datetime", wraps=datetime) as clock,
            ):
                clock.now.return_value = datetime.fromtimestamp(now, UTC)
                status_token.qualify(target, "sha256:" + "a" * 64, receipt, Mock())
            self.assertEqual(receipt["qualification"], "incomplete")
            self.assertFalse(receipt["installedEligible"])
            self.assertTrue(receipt["neutralFixtureVerified"])
            self.assertTrue(receipt["retirement"]["issuanceDenied"])
            self.assertTrue(receipt["retirement"]["credentialRejected"])
            self.assertTrue(receipt["retirement"]["deliveryUnavailable"])
            self.assertEqual(fixtures, {})
            self.assertNotIn(credential, json.dumps(receipt))
            allowed = [
                body
                for who, uri, body in calls
                if who == "status-issuer" and "/status-client/" in uri
            ]
            self.assertEqual(allowed[0]["metadata"]["uid"], "status-client-uid")
            self.assertEqual(allowed[0]["spec"]["expirationSeconds"], 600)
            self.assertEqual(allowed[0]["spec"]["boundObjectRef"]["uid"], "status-retirement-uid")
