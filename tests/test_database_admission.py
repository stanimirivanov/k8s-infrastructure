"""Exercise the public webhook, certificate and CA checks without credentials."""

import json
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from src.k8s_infrastructure_provider import isolated
from src.k8s_infrastructure_qualification import database as evidence
from tests.fixtures.database_rollout import reference

ROOT = Path(__file__).resolve().parents[1]


class AdmissionTests(unittest.TestCase):
    def setUp(self):

        self.target = isolated.Target("qual-db", "default", ROOT, "minimal-demo", 18443)
        self.created: dict = {}
        self.kube = Mock()
        self.probes = evidence.ControllerProbes(
            self.kube,
            Mock(),
            Mock(),
            Mock(),
            lambda cap: cap,
            nullcontext,
            reference,
            lambda a, b: a == b,
            "manager",
        )
        self.issuer = dict(kind="Issuer", metadata=dict(namespace="test", name="neutral"))

    def webhook(self, mutating):
        hook: dict = dict(
            name="webhook.cert-manager.io",
            failurePolicy="Fail",
            sideEffects="None",
            clientConfig=dict(
                service=dict(
                    namespace="cert-manager",
                    name="cert-manager-webhook",
                    path="/mutate" if mutating else "/validate",
                ),
                caBundle="fixture",
            ),
            rules=[
                dict(
                    apiGroups=["cert-manager.io"],
                    apiVersions=["v1"],
                    operations=["CREATE", "UPDATE"],
                    resources=["certificaterequests" if mutating else "issuers"],
                )
            ],
        )
        if not mutating:
            hook["namespaceSelector"] = {
                "matchExpressions": [
                    {
                        "key": "cert-manager.io/disable-validation",
                        "operator": "NotIn",
                        "values": ["true"],
                    }
                ]
            }
        return hook

    def test_certificate_admission_requires_both_hooks_and_exact_dry_run(self):
        hooks = [json.dumps(dict(webhooks=[self.webhook(flag)])) for flag in (True, False)]
        self.kube.side_effect = [json.dumps({"metadata": {}}), *hooks, json.dumps(self.issuer)]
        result = self.probes.certificate_admission(self.target, self.issuer)
        self.assertEqual(result["outcome"], "server-dry-run-accepted")
        self.assertIn("--dry-run=server", self.kube.call_args.args[1])
        for replies, reason in [
            (
                [
                    json.dumps(
                        dict(metadata=dict(labels={"cert-manager.io/disable-validation": "true"}))
                    )
                ],
                "bypasses",
            ),
            ([json.dumps({"metadata": {}}), "{}"], "missing or ambiguous"),
            (
                [
                    json.dumps({"metadata": {}}),
                    *hooks,
                    json.dumps(self.issuer | dict(kind="Other")),
                ],
                "different resource",
            ),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.kube.side_effect = replies
                self.probes.certificate_admission(self.target, self.issuer)

    def test_admission_waits_for_webhook_trust_before_dry_run(self):
        pending = self.webhook(True)
        pending["clientConfig"]["caBundle"] = ""
        self.kube.side_effect = [
            json.dumps({"metadata": {}}),
            *(
                json.dumps({"webhooks": [hook]})
                for hook in (pending, self.webhook(True), self.webhook(False))
            ),
            json.dumps(self.issuer),
        ]
        with patch("time.sleep") as sleep:
            result = self.probes.certificate_admission(self.target, self.issuer)
        sleep.assert_called_once_with(1)
        self.assertEqual(result["outcome"], "server-dry-run-accepted")

    def test_untrusted_webhook_expires_before_server_probe(self):
        hook = self.webhook(True)
        hook["clientConfig"]["caBundle"] = ""
        self.kube.side_effect = [json.dumps({"metadata": {}}), json.dumps(dict(webhooks=[hook]))]
        with patch("time.monotonic", side_effect=[0, 91]), self.assertRaises(TimeoutError):
            self.probes.certificate_admission(self.target, self.issuer)

    def test_unreviewed_recovery_identity_never_writes(self):
        with self.assertRaisesRegex(ValueError, "restart Certificate"):
            self.probes.create_recovery_certificate(self.target, self.issuer)
        self.kube.assert_not_called()

    def test_ca_probe_requires_disposable_target_and_public_ca(self):
        from dataclasses import replace

        with self.assertRaisesRegex(ValueError, "disposable"):
            self.probes.probe_ca_injection(replace(self.target, consumer="active"))
        self.kube.return_value = "{}"
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.probes.probe_ca_injection(self.target)

    def test_ca_probe_refuses_prepopulated_replaced_or_privileged_object(self):
        def reply(target, args, documents=None):
            if args[0] == "-n":
                return json.dumps({"data": {"ca.crt": "public"}})
            if documents:
                item = documents[0]
                item["metadata"]["uid"] = "original"
                if change == "prepopulated":
                    item["webhooks"][0]["clientConfig"]["caBundle"] = "YQ=="
                self.created = item
                return json.dumps({"kind": "List", "items": [item]})
            if change == "replaced":
                self.created["metadata"]["uid"] = "different"
            else:
                self.created["webhooks"][0]["rules"] = [{"operations": ["CREATE"]}]
            return json.dumps(self.created)

        self.kube.side_effect = reply
        for change, reason in [
            ("prepopulated", "empty bundle"),
            ("replaced", "target changed"),
            ("authority", "gained admission authority"),
        ]:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, reason):
                self.probes.probe_ca_injection(self.target)

    def test_current_issuer_and_certificate_are_required(self):

        kube, probes = self.kube, self.probes
        meta = dict(name="issuer", namespace="test", uid="expected", generation=2)
        status = dict(
            conditions=[dict(type="Ready", status="True", observedGeneration=2)],
            revision=1,
            notBefore="2026-01-01T00:00:00Z",
            notAfter="2026-02-01T00:00:00Z",
        )
        issuer = dict(kind="Issuer", metadata=meta, spec={"selfSigned": {}}, status=status)
        with self.assertRaisesRegex(ValueError, "explicit namespace"):
            probes.issuer_evidence(self.target, issuer | {"metadata": {"name": "issuer"}})
        kube.return_value = json.dumps(issuer)
        self.assertEqual(probes.issuer_evidence(self.target, issuer)["uid"], "expected")
        with self.assertRaisesRegex(ValueError, "issuer configuration"):
            probes.issuer_evidence(self.target, issuer | {"spec": {"ca": {}}})
        cert = issuer | {"kind": "Certificate", "spec": {"issuerRef": {"name": "original"}}}
        kube.return_value = json.dumps(cert)
        self.assertEqual(
            probes.certificate_evidence(self.target, [cert])["test/issuer"]["revision"], 1
        )
        for change, reason in [
            (dict(spec=dict(issuerRef=dict(name="other"))), "selection"),
            (dict(status=status | dict(revision=0)), "revision"),
            (dict(metadata=meta | dict(deletionTimestamp="now")), "identity"),
            (dict(metadata=meta | dict(generation=3)), "Ready generation"),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                kube.return_value = json.dumps(cert | change)
                probes.certificate_evidence(self.target, [cert])
