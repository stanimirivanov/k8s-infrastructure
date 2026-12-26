"""Replay network boundaries against both the wheel and the selected checkout."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from src.k8s_infrastructure_provider import network as provider
from src.k8s_infrastructure_provider.isolated import Target
from src.k8s_infrastructure_qualification import network as evidence


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.target = Target(
            "neutral",
            "local-engine",
            Path(self.enterContext(tempfile.TemporaryDirectory())),
            "isolated-network-local",
            18443,
        )
        self.kube = Mock()
        self.lifecycle = Mock()
        self.assets = Mock()
        self.network = provider.Network(self.assets, self.lifecycle, self.kube)
        self.create = Mock()
        self.checks = evidence.Qualification(
            self.kube,
            self.create,
            self.assets.selection,
            self.network.health,
            provider.require_profile,
        )

    def invoke(self, action, *options):
        command = provider.Command(
            self.network,
            evidence.tls.validate_hostname,
            self.checks.workloads,
            Mock(),
            self.checks.qualify,
            Mock(),
        )
        args = [
            action,
            "--profile",
            self.target.profile,
            "--consumer",
            self.target.consumer,
            "--docker-context",
            self.target.docker_context,
            "--state-root",
            str(self.target.state_root),
            "--https-port",
            str(self.target.https_port),
            *options,
        ]
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(command.main(args), 0, output.getvalue())
        return output.getvalue()

    def test_existing_cni_prevents_download_before_node_readiness(self):
        self.kube.return_value = "kindnet"
        with self.assertRaisesRegex(ValueError, "no in-place"):
            self.network.install(self.target)
        self.lifecycle.creation_owner.assert_called_once_with(self.target)
        self.assets.download.assert_not_called()
        self.assertEqual(self.kube.call_count, 1)

    def test_replaced_namespace_stops_fixture_creation(self):
        space = obj("Namespace", "neutral-net-a")
        self.create.return_value = obj("Namespace", "neutral-net-a")
        self.create.return_value["metadata"]["uid"] = "original"
        self.kube.side_effect = ["", "replacement"]
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.checks.create_fixtures(self.target, documents=[space])
        self.assertEqual(self.kube.call_count, 2)

    def test_tls_rejection_needs_a_matching_verification_error(self):
        import ssl

        context = ssl.create_default_context()
        expired = ssl.SSLCertVerificationError()
        expired.verify_code = 10
        with patch.object(evidence.tls, "request", side_effect=[expired, (200, [], b"")]):
            for reason in ["unexpected verification", "unexpectedly succeeded"]:
                with self.assertRaisesRegex(ValueError, reason):
                    evidence.tls.rejection(context, "neutral.localhost", 18443, wrong_host=False)
        context.check_hostname = False
        with self.assertRaisesRegex(ValueError, "hostname checking"):
            evidence.tls.request(context, "neutral.localhost", 18443, "/")

    def test_missing_positive_never_installs_policy(self):
        self.kube.side_effect = ["10.0.0.1", "10.0.0.2", "28 000"]
        with (
            patch("time.monotonic", side_effect=[0, 61]),
            self.assertRaisesRegex(ValueError, "did not converge"),
        ):
            self.checks.traffic(self.target)
        self.assertEqual(self.kube.call_count, 3)
        self.lifecycle.health.assert_not_called()

    def test_qualification_preview_matches_external_https_probes(self):
        self.lifecycle.profiles.configuration.return_value = {}
        provider_url = "https://raw.githubusercontent.com/fixture/schema.yaml"
        self.assets.selection.return_value = {"ciliumCRDs": [{"url": provider_url}]}
        self.checks = evidence.Qualification(
            self.kube,
            self.create,
            self.assets.selection,
            Mock(return_value={}),
            provider.require_profile,
        )
        preview = json.loads(self.invoke("qualify"))
        self.kube.assert_not_called()
        self.kube.side_effect = [
            "10.0.0.1",
            "10.0.0.2",
            *(["0 200"] * 4),
            "",
            "0 200",
            "28 000",
            "28 000",
            "0 200",
            "0 200",
            "0 200",
            "0 401",
            "0 200",
        ]
        with (
            patch.object(evidence.Qualification, "create_fixtures"),
            patch.object(evidence.Qualification, "tls", return_value={"trustedTLS": "observed"}),
        ):
            result = self.invoke("qualify", "--execute")
        self.assertIn('"providerAndRegistryEgress": "observed"', result)
        urls = [call.args[1][-1] for call in self.kube.call_args_list if "exec" in call.args[1]]
        self.assertEqual(
            [url for url in urls if url.startswith("https://")],
            [provider_url, "https://registry-1.docker.io/v2/"],
        )
        for host in ("raw.githubusercontent.com", "registry-1.docker.io"):
            self.assertIn(host, preview["mutations"])

    def test_resume_preflights_before_apply_and_reuses_schemas(self):
        shared = [
            obj("CustomResourceDefinition", name, spec={})
            for name in ("gatewayclasses.gateway.networking.k8s.io", "other.example")
        ]
        docs = [
            obj("Namespace", "network"),
            obj("GatewayClass", "cilium"),
            obj("Deployment", "controller", spec={"template": {"spec": {"containers": [{}]}}}),
        ]
        self.assets.render.return_value = shared, docs
        self.assets.download.return_value = b"chart", shared
        self.assets.labels.return_value = {}
        self.assets.selection.return_value = {
            "cilium": {"version": "1"},
            "gateway": {"version": "2"},
        }
        self.lifecycle.source_identity.return_value = {"providerRevision": "sample"}
        self.lifecycle.profiles.configuration.return_value = {}
        self.lifecycle.finish_creation.return_value = {}
        self.lifecycle.runtime.incarnation.return_value = "fixture"

        def kube(target, args, items=None, **kwargs):
            if args[0] == "get":
                return json.dumps(
                    {"items": shared[:1] if items == shared + [docs[0], docs[2]] else items}
                )
            return ""

        self.kube.side_effect = kube
        preview = json.loads(self.invoke("apply"))
        self.assertIn("Cilium and Gateway API", preview["mutations"])
        self.kube.assert_not_called()
        self.invoke("apply", "--execute")
        calls = self.kube.call_args_list
        self.assertEqual(
            [c.args[2] for c in calls if c.args[1][0] == "apply"], [shared[1:], docs[:1], docs[1:]]
        )
        for call in calls:
            if call.args[1][0] == "apply":
                self.assertEqual(
                    call.args[1],
                    [
                        "apply",
                        "--server-side",
                        "--field-manager=k8s-infrastructure-network",
                        "-f",
                        "-",
                    ],
                )
        self.assertEqual(
            calls[4].args[1],
            [
                "wait",
                "--for=condition=Established",
                "crd/gatewayclasses.gateway.networking.k8s.io",
                "crd/other.example",
                "--timeout=60s",
            ],
        )
        self.assertEqual(calls[5].args[2], docs[1:2])
        self.lifecycle.finish_creation.assert_called_once()
        with self.assertRaisesRegex(ValueError, "cold Cilium"):
            self.network.install_apis(self.target, shared, docs, fresh=True)
        self.assert_health_observes_without_writes()

    def assert_health_observes_without_writes(self):
        self.kube.reset_mock()
        preview = json.loads(self.invoke("health"))
        self.assertIn("no desired-state mutation", preview["mutations"])
        self.kube.assert_not_called()
        status = json.loads(self.invoke("health", "--execute"))
        self.assertFalse(any(c.args[1][0] == "apply" for c in self.kube.call_args_list))
        self.assertEqual(status["trafficAndTLS"], "requires separate qualify action")
        self.assertEqual(status["listener"]["address"], "127.0.0.1")

    def test_inventory_and_admission_drift_refuse_readiness(self):
        self.assets.labels.return_value = {}
        config = obj("ConfigMap", "config", data={"a": "1"})
        policy = obj("ValidatingAdmissionPolicy", "gateway")
        policy["metadata"]["generation"] = 2
        for desired, actual, error in [
            (config, None, "missing"),
            (config, config | {"data": {}}, "drift"),
            (config, config | {"data": {"a": "1", "b": "2"}}, "Unexpected Cilium"),
            (
                obj("ClusterRole", "role"),
                obj("ClusterRole", "role", aggregationRule=True),
                "aggregate",
            ),
            (
                policy,
                policy | {"status": {"typeChecking": {"expressionWarnings": ["warning"]}}},
                "type checking failed",
            ),
            (policy, policy, "incomplete"),
        ]:
            self.kube.return_value = json.dumps({"items": [actual] if actual else []})
            with (
                self.subTest(error),
                patch("time.monotonic", side_effect=[0, 61]),
                self.assertRaisesRegex(ValueError, error),
            ):
                self.network.observe(self.target, [], [desired])
        self.kube.side_effect = [
            json.dumps(policy),
            json.dumps(policy | {"status": {"observedGeneration": 2}}),
            "",
        ]
        self.assets.selection.return_value = {
            "cilium": {"version": "1"},
            "gateway": {"version": "2"},
        }
        with patch("time.sleep"):
            self.network.observe(self.target, [], [policy], source={})

    def test_cli_dispatch_and_refusals(self):
        network = Mock()
        qualify = Mock(return_value={})
        minimal = Mock(return_value={})
        command = provider.Command(
            network, evidence.tls.validate_hostname, Mock(), Mock(), qualify, minimal
        )
        args = [
            "--consumer",
            "qual-test",
            "--state-root",
            str(self.target.state_root),
            "--docker-context",
            "local-engine",
            "--https-port",
            "18443",
            "--execute",
            "--profile",
        ]
        regular = [*args, self.target.profile]
        small = [*args, "minimal-demo"]
        with redirect_stdout(io.StringIO()) as output, tempfile.TemporaryDirectory() as root:
            self.assertEqual(command.main(["health"]), 1)
            for action, operation in [
                ("apply", network.resume),
                ("handoff", network.health),
                ("health", network.health),
                ("qualify", qualify),
                ("remove", network.lifecycle.down),
            ]:
                operation.return_value = {}
                confirmation = ["--confirm-delete", "qual-test-local"] if action == "remove" else []
                self.assertEqual(command.main([action, *regular, *confirmation]), 0)
                operation.assert_called()
            for argv in [
                ["health", *small],
                ["qualify", *small],
                ["apply", *regular, "--host-id", "x"],
            ]:
                self.assertEqual(command.main(argv), 1)
            path = Path(root) / "request"
            argv = ["qualify", *small, "--request", str(path), "--host-id", "host"]
            path.write_text("private-input")
            self.assertEqual(command.main(argv), 1)
            path.write_text("{}")
            self.assertEqual(command.main(argv), 0)
            minimal.assert_called_once()
            network.health.side_effect = OSError("private-input")
            self.assertEqual(command.main(["health", *regular]), 1)
            self.assertNotIn("private-input", output.getvalue())

    def test_missing_parent_condition_and_foreign_acceptance_never_pass(self):
        denied = {"type": "Accepted", "status": "False", "observedGeneration": 1}
        for states in [[], [denied | {"status": "True"}], [denied | {"observedGeneration": 0}]]:
            parents = [{"conditions": [denied]}, {"conditions": states}]
            self.kube.return_value = json.dumps(
                {"metadata": {"generation": 1}, "status": {"parents": parents}}
            )
            with (
                patch("time.monotonic", side_effect=[0, 121]),
                self.assertRaisesRegex(ValueError, "did not reach False"),
            ):
                self.checks.wait_condition(
                    self.target, "b", "httproute", "foreign", ("Accepted", "False")
                )

    def test_policy_denials_are_bracketed_by_positive_controls(self):
        self.assets.selection.return_value = {"ciliumCRDs": [{"url": "https://provider.invalid"}]}
        self.kube.side_effect = [
            "10.0.0.1",
            "10.0.0.2",
            *(["0 200"] * 4),
            "",
            "0 200",
            "28 000",
            "28 000",
            "0 200",
            "0 200",
            "0 200",
            "0 401",
            "0 200",
        ]
        self.assertEqual(self.checks.traffic(self.target)["crossConsumerIngress"], "denied")
        self.assertEqual(self.kube.call_args_list[6].args[1], ["create", "-f", "-"])
        self.assertEqual(self.kube.call_count, 15)

    def test_tls_rejects_changed_browser_semantics_and_unselected_routes(self):
        hostname = "neutral.localhost"
        host = hostname + ":18443"
        cookie = "network-probe=neutral; Secure; HttpOnly; SameSite=Lax"
        headers = {"Host": [host], "Origin": "https://" + host, "Cookie": "network-probe=neutral"}
        good = (200, [], json.dumps({"headers": headers}))
        session = (200, [("Set-Cookie", cookie)], "")
        for responses, message in [
            ([(200, [], json.dumps({"headers": {}}))], "omitted"),
            ([(200, [], json.dumps({"headers": {"Host": [host, host]}}))], "ambiguous"),
            ([(200, [], json.dumps({"headers": {"Host": "other"}}))], "changed neutral"),
            ([good, good], "secure session"),
            ([good, session, good], "unselected"),
            ([OSError(), (503, [], b""), good, session, (404, [], b"")], None),
        ]:
            with (
                self.subTest(message),
                patch.object(evidence.Qualification, "wait_condition"),
                patch.object(evidence.tls, "request", side_effect=responses),
                patch.object(evidence.tls, "rejection"),
                patch.object(evidence.tls, "wrong_host_rejection", return_value="sni"),
                patch("time.sleep"),
            ):
                if message:
                    with self.assertRaisesRegex(ValueError, message):
                        self.checks.tls(self.target, hostname)
                else:
                    self.assertFalse(
                        self.checks.tls(self.target, hostname)["hostTrustStoreChanged"]
                    )

    def test_qualification_requires_both_evidence_producers(self):
        checks = evidence.Qualification(
            self.kube, Mock(), Mock(), Mock(return_value={}), provider.require_profile
        )
        with (
            patch.object(evidence.Qualification, "create_fixtures"),
            patch.object(evidence.Qualification, "traffic", return_value={"policy": True}),
            patch.object(
                evidence.Qualification,
                "tls",
                side_effect=[ValueError("bad CA"), {"trustedTLS": "observed"}],
            ),
        ):
            with self.assertRaisesRegex(ValueError, "bad CA"):
                checks.qualify(self.target, "neutral.localhost")
            result = checks.qualify(self.target, "neutral.localhost")
        self.assertEqual(result["trafficAndTLS"], "observed")
        self.assertTrue(result["networkEvidence"]["policy"])


def obj(kind, name, **fields):
    return {"apiVersion": "v1", "kind": kind, "metadata": {"name": name}, **fields}
