"""Exercise the pinned provider operations independent of checkout imports."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from src.k8s_infrastructure_provider.argo_cd import Bootstrap, Controllers

ROOT = Path(__file__).resolve().parents[1]
UID = "10000000-0000-4000-8000-000000000001"
ACTIONS = ("validate", "bootstrap", "health")


class ProviderTests(unittest.TestCase):
    bootstrap_type = Bootstrap
    controller_type = Controllers

    def setUp(self):
        self.enterContext(
            patch("subprocess.Popen", side_effect=AssertionError("unexpected external command"))
        )
        self.state = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.run_tool = Mock()
        self.health = Mock()
        self.install = self.bootstrap_type(
            ROOT, "argocd", "k8s-infrastructure", "kind-perfeng-local", self.run_tool, self.health
        )
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def invoke(self, action, *options):
        return self.install.main(
            [action, "--state-root", str(self.state), *options], actions=ACTIONS
        )

    def test_uid_bound_bootstrap_cannot_take_over_legacy_namespace(self):
        legacy = {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {
                "name": "argocd",
                "labels": {
                    "app.kubernetes.io/managed-by": "perfeng-environment",
                    "perfeng.io/purpose": "gitops-control-plane",
                },
            },
        }
        self.run_tool.side_effect = [UID, json.dumps(legacy)]
        self.assertEqual(self.invoke("bootstrap", "--expected-cluster-uid", UID, "--execute"), 1)
        self.assertIn("unexpected owner", self.output.getvalue())
        self.assertEqual(self.run_tool.call_count, 2)
        self.assertFalse(any("apply" in call.args[0] for call in self.run_tool.call_args_list))

    def test_preview_and_two_fresh_bootstraps_have_identical_native_commands(self):
        args = ["--expected-cluster-uid", UID]
        self.assertEqual(self.invoke("validate"), 0)
        self.assertEqual(self.invoke("bootstrap", *args), 0)
        preview = [
            json.loads(line) for line in self.output.getvalue().splitlines() if line.startswith("[")
        ]
        self.assertEqual(len(preview), 11)
        self.assertIn("--field-manager=k8s-infrastructure", preview[2])
        self.assertNotIn("--force-conflicts", preview[2])
        self.assertIn(str(self.state / ".local/perfeng-local.kubeconfig"), preview[2])
        self.health.assert_not_called()
        self.run_tool.assert_not_called()
        owned = json.dumps(self.install.load_yaml(ROOT / self.install.BOOTSTRAP / "namespace.yaml"))
        for previous in ("", owned):
            self.run_tool.reset_mock()
            self.run_tool.side_effect = [UID, previous, "", owned, *([""] * 7)]
            self.assertEqual(self.invoke("bootstrap", *args, "--execute"), 0)
            self.assertEqual([call.args[0] for call in self.run_tool.call_args_list], preview)
            self.health.assert_called_with(self.state)
        self.assertEqual(self.health.call_count, 2)

    def test_replacement_and_foreign_owner_stop_before_apply(self):
        for responses, message in (
            (["replacement"], "cluster UID differs"),
            ([UID, '{"kind":"Secret"}'], "Invalid Argo CD namespace response"),
        ):
            with self.subTest(message=message):
                self.run_tool.reset_mock()
                self.run_tool.side_effect = responses
                self.assertEqual(
                    self.invoke("bootstrap", "--expected-cluster-uid", UID, "--execute"), 1
                )
                self.assertIn(message, self.output.getvalue())
                self.assertFalse(
                    any("apply" in call.args[0] for call in self.run_tool.call_args_list)
                )

    def test_malformed_namespace_after_apply_stops_before_rollouts(self):
        self.run_tool.side_effect = [UID, "", "", "[]"]
        self.assertEqual(self.invoke("bootstrap", "--expected-cluster-uid", UID, "--execute"), 1)
        self.assertIn("Invalid Argo CD namespace response", self.output.getvalue())
        self.assertEqual(self.run_tool.call_count, 4)
        self.assertIn("apply", self.run_tool.call_args_list[2].args[0])
        self.assertIn("get", self.run_tool.call_args_list[3].args[0])

    def test_read_only_health_retains_failed_rollout_and_bounds_large_pod_list(self):
        owned = json.dumps(self.install.load_yaml(ROOT / self.install.BOOTSTRAP / "namespace.yaml"))
        pod = {"metadata": {"name": "https://operator:private@host/path"}}
        self.run_tool.side_effect = [
            owned,
            ValueError("private"),
            "{}",
            json.dumps({"items": [pod] * 1000}),
        ]
        self.assertEqual(self.invoke("health", "--execute"), 1)
        output = self.output.getvalue()
        self.assertIn("Omitted 990 Pod summaries", output)
        self.assertIn("did not complete its rollout within 300s", output)
        self.assertNotIn("private", output)
        self.assertNotIn("operator", output)
        self.assertFalse(any("apply" in call.args[0] for call in self.run_tool.call_args_list))

    def test_invalid_uid_options_stop_offline(self):
        for action in ("health", "validate"):
            self.assertEqual(self.invoke(action, "--expected-cluster-uid", UID, "--execute"), 1)
        self.health.assert_not_called()
        self.run_tool.assert_not_called()

    def test_controller_operations_refuse_consumer_resources(self):
        controllers = self.controller_type(self.run_tool)
        for operation in (controllers.wait_for_workload, controllers.workload_diagnostics):
            with self.assertRaisesRegex(ValueError, "reviewed Argo CD controller"):
                operation(["kubectl"], "application", "consumer")
        self.run_tool.assert_not_called()

    def test_provider_rejects_unreviewed_identity_before_access(self):
        for identity in (
            ("other", "k8s-infrastructure", "kind-perfeng-local"),
            ("argocd", "other", "kind-perfeng-local"),
            ("argocd", "k8s-infrastructure", "other"),
        ):
            with self.subTest(identity=identity), self.assertRaisesRegex(ValueError, "identity"):
                self.bootstrap_type(ROOT, *identity, self.run_tool, self.health)
        self.health.assert_not_called()
        self.run_tool.assert_not_called()
