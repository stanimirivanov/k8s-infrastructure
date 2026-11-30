"""Check the registered capability bootstrap before its first mutation."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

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
