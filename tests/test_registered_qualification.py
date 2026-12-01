"""Check the registered capability bootstrap before its first mutation."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import call, patch

from scripts.providers.local_kind import registered_qualification as qualification


class RegisteredQualificationTests(TestCase):
    def target(self):
        return qualification.QualificationTarget(
            consumer="qual-demo",
            docker_context="default",
            state_root=Path(__file__).resolve().parent,
            profile="isolated-network-local",
            https_port=18453,
            registration="qualification/demo",
            cluster="neutral-qualification",
            provider_revision="a" * 40,
            selected_kubeconfig=Path("/fixture/kubeconfig"),
            expected_uid="7acdeebd-5c0d-4c59-b9d0-06e3a617c2ff",
        )

    def test_refuses_a_replacement_cluster_before_asset_download_or_apply(self):
        target = self.target()
        with (
            patch.object(qualification.runtime, "incarnation", return_value="b" * 36),
            patch.object(qualification.network_assets, "download") as download,
            self.assertRaisesRegex(ValueError, "identity changed"),
        ):
            qualification.qualify(target, Path("/fixture/audit-policy.json"))
        download.assert_not_called()

    def test_network_cleanup_is_preconditioned_on_the_created_fixture_uids(self):
        target = self.target()
        selected, foreign = qualification.network_fixtures.namespaces(target)
        spaces = {
            name: {"kind": "Namespace", "metadata": {"name": name, "uid": f"created-{name}"}}
            for name in (selected, foreign)
        }
        gateway = {
            "kind": "Gateway",
            "metadata": {"name": "neutral-https", "namespace": selected, "uid": "created-gateway"},
        }

        def kubectl(_target, args, _input=None):
            if args[2:4] == ["get", "pod"]:
                return f"{target.name}-{'worker' if args[1] == selected else 'control-plane'}"
            if args[2:4] == ["get", "service"]:
                return "10.96.5.8"
            return ""

        def tls(_target, _hostname, *, gateway_created):
            gateway_created(gateway)
            return {"trustedTLS": "observed"}

        with (
            patch.object(qualification.network, "require_fresh_cni"),
            patch.object(qualification.network_assets, "download", return_value=()),
            patch.object(qualification.network_assets, "render", return_value=([], [])),
            patch.object(qualification.network, "install_apis"),
            patch.object(qualification.network, "apply_objects"),
            patch.object(
                qualification.network,
                "observe",
                return_value={"ciliumVersion": "1.2.3", "gatewayAPIVersion": "1.2.3"},
            ),
            patch.object(qualification, "observe_nodes", return_value={}),
            patch.object(qualification.runtime, "incarnation", return_value=target.expected_uid),
            patch.object(qualification.network_probe, "create_fixtures", return_value=spaces),
            patch.object(qualification.network_probe, "expect_probe"),
            patch.object(qualification.network_probe, "tls", side_effect=tls),
            patch.object(qualification, "kube", side_effect=kubectl),
            patch.object(
                qualification.database_probe,
                "get",
                side_effect=AssertionError("replaceable name lookup"),
            ),
            patch.object(qualification.database_probe, "uid_delete") as delete,
        ):
            self.assertTrue(qualification.qualify_network(target)["qualificationGatewayRemoved"])
        self.assertEqual(
            delete.call_args_list,
            [call(target, gateway), call(target, spaces[selected]), call(target, spaces[foreign])],
        )

    def test_retry_resumes_only_completed_phases_for_the_exact_revision_and_uid(self):
        with TemporaryDirectory() as path:
            target = replace(self.target(), state_root=Path(path))
            policy = target.directory / "audit-policy.json"
            with (
                patch.object(
                    qualification.runtime, "incarnation", return_value=target.expected_uid
                ),
                patch.object(
                    qualification.registered_audit, "approved_scope", return_value=(None, "f" * 64)
                ),
                patch.object(
                    qualification, "qualify_network", return_value={"clusterDNS": True}
                ) as network,
                patch.object(
                    qualification, "qualify_database", return_value={"postgresReadWrite": True}
                ) as database,
                patch.object(
                    qualification, "qualify_workflows", return_value={"neutralExecution": True}
                ) as workflows,
                patch.object(
                    qualification.registered_audit,
                    "qualify",
                    side_effect=[ValueError("audit failure"), {"fixturesRemoved": True}],
                ) as audit,
            ):
                with self.assertRaises(qualification.failure.Failure):
                    qualification.qualify(target, policy)
                receipt = target.directory / "substrate-qualification.json"
                self.assertEqual(json.loads(receipt.read_text())["outcome"], "failed")
                mismatched = replace(target, provider_revision="b" * 40)
                with self.assertRaisesRegex(ValueError, "exact registered target"):
                    qualification.qualify(mismatched, policy)
                qualified = qualification.qualify(target, policy)
                self.assertEqual(qualified["outcome"], "qualified")
                self.assertEqual(qualification.qualify(target, policy), qualified)
                network.assert_called_once_with(target)
                database.assert_called_once_with(target)
                workflows.assert_called_once_with(target)
                self.assertEqual(audit.call_count, 2)

    def test_private_handoff_binds_the_exact_registered_target(self):
        target = self.target()
        evidence = qualification.target_identity(target)
        self.assertEqual(
            evidence["target"],
            {
                "registration": "qualification/demo",
                "clusterName": "neutral-qualification",
                "kubeSystemUid": target.expected_uid,
            },
        )
        self.assertEqual(evidence["providerRevision"], "a" * 40)
        self.assertEqual(evidence["context"], "kind-neutral-qualification")
        self.assertEqual(evidence["profile"], "kind-recovery-qualification")
        self.assertNotIn("kubeconfig", evidence)
