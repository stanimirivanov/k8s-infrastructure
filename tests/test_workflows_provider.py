"""Replay the selected Workflows release without a cluster or upstream connection."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import workflows
from src.k8s_infrastructure_provider import assets
from src.k8s_infrastructure_provider.argo_workflows import Workflows
from tests.fixtures import asset_http


class WorkflowsTests(unittest.TestCase):
    api = Workflows
    transport = assets

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / workflows.ADDON
        self.folder.mkdir(parents=True)
        self.namespace = json.dumps(workflows.validate_namespace())
        (self.folder / "namespace.yaml").write_text(self.namespace)
        self.selection = workflows.load_selection()
        self.resources = asset_http.workflow_resources(workflows.CRDS)
        self.kind = Mock(CONTEXT="kind-perfeng-local")
        self.kind.normalize_state_root.return_value = self.root
        self.kind.kubeconfig.return_value = self.root / ".local/perfeng-local.kubeconfig"
        self.operator = self.api(self.root, self.kind)
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(asset_http.environment(self.root))

    def stage(self, size=None):
        data = "\n---\n".join(map(json.dumps, self.resources)).encode()
        if size:
            data = (data + b"\n#").ljust(size, b"x")
        asset_http.stage(self.root, self.selection, data)
        (self.folder / "release.json").write_text(json.dumps(self.selection))
        return data

    def test_limit_applies_to_staged_bytes_and_worker_streams(self):
        limit = 16 * 1024 * 1024
        self.assertEqual(workflows.MAX_MANIFEST_BYTES, limit)
        for size in (limit - 1, limit):
            data = self.stage(size)
            self.transport.validate_manifest(data, self.selection)
            self.assertEqual(self.transport.download_manifest(self.selection), data)
        data = self.stage(limit + 1)
        with self.assertRaises(self.transport.DownloadError) as staged:
            self.transport.validate_manifest(data, self.selection)
        with self.assertRaises(self.transport.DownloadError) as fetched:
            self.transport.download_manifest(self.selection)
        self.assertIs(staged.exception.failure, self.transport.Failure.SIZE)
        self.assertIs(fetched.exception.failure, self.transport.Failure.SIZE)

    def test_preview_health_and_asset_check_have_distinct_effects(self):
        self.stage()
        self.kind.run.side_effect = [self.namespace, "", ""]
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected transfer")):
            for action in ("validate", "bootstrap", "health"):
                self.assertEqual(self.operator.main([action]), 0)
            self.kind.run.assert_not_called()
            self.kind.execute.assert_not_called()
            self.assertEqual(self.operator.main(["health", "--execute"]), 0)
            self.assertEqual(self.kind.run.call_count, 3)
            self.assertTrue(
                all("apply" not in call.args[0] for call in self.kind.run.call_args_list)
            )
        self.kind.reset_mock()
        self.assertEqual(self.operator.main(["asset-check"]), 0)
        self.assertFalse(self.kind.method_calls)

    def test_bootstrap_checks_matching_digest_before_any_write(self):
        args = ["bootstrap", "--execute"]
        self.kind.run.return_value = self.namespace
        for kind, field, value in (
            ("Role", "rules", [{"verbs": ["*"]}]),
            ("Deployment", "metadata", {"name": "unexpected"}),
            ("ServiceAccount", "metadata", {"name": "foreign"}),
        ):
            with self.subTest(kind=kind):
                item = next(doc for doc in self.resources if doc["kind"] == kind)
                with patch.dict(item, {field: value}):
                    self.stage()
                    self.assertEqual(self.operator.main(args), 1)
                    self.kind.run.assert_called_once()
                    self.assertIn("get", self.kind.run.call_args.args[0])
                    self.kind.reset_mock()
        data = self.stage()
        self.assertEqual(self.operator.main(args), 0)
        writes = [c for c in self.kind.run.call_args_list if "apply" in c.args[0]]
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[1].kwargs["input_data"], data)
        self.assertTrue(all("--force-conflicts" not in c.args[0] for c in writes))

    def test_namespace_recheck_stops_before_controller_apply(self):
        self.stage()
        for response in ([], {"metadata": []}, {"metadata": {"labels": []}}):
            with self.subTest(response=response):
                self.kind.run.reset_mock()
                self.kind.run.side_effect = [self.namespace, "", json.dumps(response)]
                self.assertEqual(self.operator.main(["bootstrap", "--execute"]), 1)
                calls = self.kind.run.call_args_list
                self.assertEqual(len(calls), 3)
                self.assertEqual(calls[1].args[0][-1], str(self.folder / "namespace.yaml"))
                self.assertEqual(calls[2].args, calls[0].args)
                self.assertFalse(any("input_data" in call.kwargs for call in calls))
        self.assertIn("Invalid Argo Workflows namespace response", self.output.getvalue())

    def test_invalid_identity_stops_before_transfer_or_host_access(self):
        self.stage()
        (self.folder / "namespace.yaml").write_text("{}")
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected transfer")):
            for action in ("bootstrap", "health", "asset-check", "validate"):
                self.assertEqual(self.operator.main([action, "--execute"]), 1)
            (self.folder / "namespace.yaml").write_text(self.namespace)
            with self.assertRaisesRegex(ValueError, "Unknown Argo Workflows action"):
                self.operator.execute("delete")
            self.kind.execute.assert_not_called()
            self.kind.run.assert_not_called()
            self.kind.CONTEXT = "other"
            with self.assertRaisesRegex(ValueError, "context"):
                self.api(self.root, self.kind)
