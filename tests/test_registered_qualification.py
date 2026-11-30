"""Check the registered capability bootstrap before its first mutation."""

from pathlib import Path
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
