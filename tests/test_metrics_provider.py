"""Exercise the installed metrics command at its injected host boundary."""

import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from src.k8s_infrastructure_provider.resource_metrics import Metrics
from tests.test_resource_metrics import NOW, node, request


class MetricsTests(unittest.TestCase):
    api = Metrics

    def setUp(self):
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected tool")))
        clock = self.enterContext(patch(f"{self.api.__module__}.datetime", wraps=datetime))
        clock.now.return_value = NOW
        self.kind = Mock(NAME="perfeng-local", CONTEXT="kind-perfeng-local")
        self.metrics = self.api(Path.cwd(), self.kind)
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def test_preview_and_missing_confirm_never_contact_host(self):
        for action in ("enable-serving", "inspect", "approve", "serving-tls", "health"):
            self.assertEqual(self.metrics.main([action]), 0)
            self.assertIn(f"Preview only: {action}.", self.output.getvalue())
        for action in ("enable-serving", "approve", "serving-tls"):
            self.assertEqual(self.metrics.main([action, "--execute"]), 1)
        for args in (
            ["approve", "--confirm", "perfeng-local"],
            ["health", "--namespace", "bad!"],
        ):
            self.assertEqual(self.metrics.main([*args, "--execute"]), 1)
        self.assertEqual(self.kind.method_calls, [])

    def test_inspect_reports_only_public_fields_and_bounds_the_inventory(self):
        selected = request()
        selected["metadata"]["creationTimestamp"] = NOW.isoformat()
        for items, status in (([selected], 0), ([{}] * 257, 1)):
            self.kind.run.side_effect = [*self.inventory(), json.dumps({"items": items})]
            self.assertEqual(self.metrics.main(["inspect", "--execute"]), status)
        output = self.output.getvalue()
        self.assertIn("csr-reviewed", output)
        self.assertIn("CSR inventory exceeds its bound", output)
        self.assertNotIn(selected["spec"]["request"], output)
        for call in self.kind.run.call_args_list:
            self.assertIn("get", call.args[0])

    def test_enable_refuses_foreign_container_before_docker_exec(self):
        self.kind.NODE_IMAGE = "kindest/node:v1@sha256:" + "a" * 64
        foreign = {"cluster": "other", "image": self.kind.NODE_IMAGE, "id": "b" * 64}
        self.kind.run.side_effect = [*self.inventory(), json.dumps(foreign)]
        args = ["enable-serving", "--execute", "--confirm", "perfeng-local"]
        self.assertEqual(self.metrics.main(args), 1)
        self.assertIn("kind ownership differs", self.output.getvalue())
        self.assertEqual(self.kind.run.call_args.args[0][:2], ["docker", "inspect"])

    def inventory(self):
        items = []
        for index, (suffix, workload) in enumerate(
            (
                ("control-plane", "control-plane"),
                ("worker", "performance-generator"),
                ("worker2", "sut"),
            )
        ):
            item = node()
            item["metadata"].update(
                name=f"perfeng-local-{suffix}",
                uid=f"00000000-0000-4000-8000-00000000000{index}",
                labels={"workload": workload},
                creationTimestamp=(NOW - timedelta(days=1)).isoformat(),
            )
            item["status"]["conditions"] = [
                {"type": key, "status": "True" if key == "Ready" else "False"}
                for key in ("Ready", "MemoryPressure", "DiskPressure", "PIDPressure")
            ]
            items.append(item)
        return [
            json.dumps({"metadata": {"uid": "10000000-0000-4000-8000-000000000001"}}),
            json.dumps({"items": items}),
        ]

    def test_public_handoff_refuses_trailing_private_material_without_rotation(self):
        import base64

        from src.k8s_infrastructure_provider.resource_metrics import compat

        secret = compat.serving_secret("monitoring", NOW)
        annotations = secret["metadata"]["annotations"]
        extra = base64.b64decode(annotations[compat.CA_ANNOTATION]) + base64.b64decode(
            secret["data"]["tls.key"]
        )
        annotations[compat.CA_ANNOTATION] = base64.b64encode(extra).decode()
        self.kind.run.side_effect = [*self.inventory(), json.dumps(secret), *self.inventory()]
        self.assertEqual(
            self.metrics.main(["serving-tls", "--execute", "--confirm", "perfeng-local"]), 1
        )
        self.assertNotIn(annotations[compat.CA_ANNOTATION], self.output.getvalue())
        self.assertFalse(any("input_data" in c.kwargs for c in self.kind.run.call_args_list))

    def test_explicit_approval_rechecks_incarnation_and_retains_concurrency_identity(self):
        args = [
            "approve",
            "--execute",
            "--confirm",
            "perfeng-local",
            "--node",
            "perfeng-local-worker",
            "--request",
            "csr-reviewed",
        ]
        for case in ("username", "stale", "name", "unversioned", "replacement", "valid"):
            with self.subTest(case=case):
                selected = request()
                now = NOW
                if case == "username":
                    selected["spec"]["username"] = "system:node:other"
                if case == "name":
                    selected["metadata"]["name"] = "other"
                if case == "unversioned":
                    del selected["metadata"]["resourceVersion"]
                if case == "stale":
                    now -= timedelta(hours=2)
                selected["metadata"]["creationTimestamp"] = now.isoformat()
                current = self.inventory()
                if case == "replacement":
                    current[0] = current[0].replace("10000000-", "20000000-")
                self.kind.run.reset_mock()
                self.kind.run.side_effect = [*self.inventory(), json.dumps(selected), *current, ""]
                self.assertEqual(self.metrics.main(args), 0 if case == "valid" else 1)
                writes = [c for c in self.kind.run.call_args_list if "input_data" in c.kwargs]
                self.assertEqual(len(writes), int(case == "valid"))
                self.assertNotIn(selected["spec"]["request"], self.output.getvalue())
                if writes:
                    self.assertIn("replace", writes[0].args[0])
                    body = json.loads(writes[0].kwargs["input_data"])
                    self.assertEqual(body["metadata"], selected["metadata"])
                    self.assertEqual(body["status"]["conditions"][0]["type"], "Approved")

    def test_unrelated_context_is_refused_before_any_host_call(self):
        self.kind.CONTEXT = "kind-other"
        with self.assertRaisesRegex(ValueError, "identity"):
            self.api(Path.cwd(), self.kind)
        self.assertEqual(self.kind.method_calls, [])

    def test_existing_secret_handoff_and_health_use_only_the_bound_context(self):
        from src.k8s_infrastructure_provider.resource_metrics import compat

        secret = compat.serving_secret("monitoring", NOW)
        inventory = self.inventory()
        ca = secret["metadata"]["annotations"][compat.CA_ANNOTATION]
        self.kind.run.side_effect = [*inventory, json.dumps(secret), *inventory]
        self.assertEqual(
            self.metrics.main(["serving-tls", "--execute", "--confirm", "perfeng-local"]), 0
        )
        self.assertIn(ca, self.output.getvalue())
        self.assertNotIn(secret["data"]["tls.key"], self.output.getvalue())
        api = {
            "metadata": {"name": "v1beta1.metrics.k8s.io"},
            "spec": {
                "service": {"name": "metrics-server", "namespace": "monitoring", "port": 443},
                "caBundle": ca,
            },
            "status": {"conditions": [{"type": "Available", "status": "True"}]},
        }
        samples = {
            "kind": "NodeMetricsList",
            "apiVersion": "metrics.k8s.io/v1beta1",
            "items": [
                {
                    "metadata": item["metadata"],
                    "timestamp": NOW.isoformat(),
                    "window": "15s",
                    "usage": {"cpu": "1m", "memory": "1Mi"},
                }
                for item in json.loads(inventory[1])["items"]
            ],
        }
        self.kind.run.side_effect = [*inventory, json.dumps(api), json.dumps(samples), *inventory]
        self.assertEqual(self.metrics.main(["health", "--execute"]), 0)
        self.assertIn("Verified resource metrics for all three", self.output.getvalue())
        for call in self.kind.run.call_args_list:
            self.assertEqual(
                call.args[0][:7],
                [
                    "kubectl",
                    "--kubeconfig",
                    str(Path.cwd() / ".local/perfeng-local.kubeconfig"),
                    "--context",
                    "kind-perfeng-local",
                    "--namespace",
                    "monitoring",
                ],
            )
            self.assertIn("get", call.args[0])
            self.assertNotIn("input_data", call.kwargs)
