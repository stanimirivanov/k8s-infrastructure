"""Exercise failed rollouts with synthetic API responses only."""

import io
import json
import unittest
from contextlib import chdir, redirect_stdout
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import argocd
from scripts import argocd_status as status


class RolloutDiagnosticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(
            patch("subprocess.Popen", side_effect=AssertionError("unexpected external command"))
        )

    def failure(self, pods, workload=None):
        output = io.StringIO()
        failure = status.local_kind.CommandFailure("expired", exit_code=1)
        with (
            patch.object(
                status.local_kind,
                "run",
                side_effect=[
                    failure,
                    json.dumps(workload or {"status": {"readyReplicas": 2}}),
                    json.dumps({"items": pods}),
                ],
            ) as run,
            redirect_stdout(output),
            self.assertRaisesRegex(ValueError, "argocd-server.*within 300s") as raised,
        ):
            status.wait_for_workload(["kubectl"], "deployment", "argocd-server")
        self.assertIs(raised.exception.__cause__, failure)
        self.assertEqual(run.call_args_list[0].args[0][-1], "--timeout=300s")
        self.assertEqual(run.call_count, 3)
        return output.getvalue().splitlines()[1:]

    def test_limit_counts_valid_pods_and_keeps_controller(self):
        for count in (9, 10, 11, 1000):
            with self.subTest(count=count):
                lines = self.failure(
                    [None, *({"metadata": {"name": f"pod-{i}"}} for i in range(count))]
                )
                self.assertIn("Deployment argocd-server: desired=1, updated=0, ready=2", lines[0])
                self.assertEqual(len(lines), 1 + min(count, 10) + int(count > 10))
                self.assertTrue(lines[1].startswith("Pod pod-0:"))
                if count > 10:
                    self.assertEqual(lines[-1], f"Omitted {count - 10} Pod summaries")

    def test_remote_fields_are_single_line_redacted_and_bounded(self):
        token = "github_pat_" + "x" * 50
        field = (
            f"ImagePull\r\n failed\t{token} HTTPS://operator:private@host/\x1b\u202e\ud800"
            + "z" * 5000
        )
        pod = {
            "metadata": {"name": field},
            "status": {
                "phase": field,
                "containerStatuses": [
                    {"ready": True, "restartCount": 7, "state": {"waiting": {"reason": field}}}
                ],
            },
        }
        lines = self.failure([pod], {"spec": {"replicas": field}, "status": {"readyReplicas": 1}})
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertTrue(line.isprintable())
            self.assertLessEqual(len(line), 400)
            self.assertNotIn("operator", line)
            self.assertNotIn("private", line)
            self.assertNotIn("github_pat_", line)
        self.assertIn("ready=1", lines[0])
        self.assertIn("ready=1/1, restarts=7, reason=ImagePull failed [redacted]", lines[1])
        self.assertIn("HTTPS://[redacted]@host/", lines[1])

    def test_field_boundaries(self):
        for size in (0, 79, 80, 81):
            with self.subTest(size=size):
                name = "n" * size
                line = status.pod_summary({"metadata": {"name": name}})
                expected = name if size <= 80 else "n" * 77 + "..."
                self.assertTrue(line.startswith(f"Pod {expected}:"))
        self.assertEqual(status.compact_message("too long", 2), "..")
        self.assertEqual(status.compact_message("too long", 0), "")

    def test_redaction_precedes_truncation_and_limits_combined_reasons(self):
        token = "ghp_" + "a" * 40
        self.assertNotIn("ghp_", status.compact_message("x" * 68 + " " + token, 80))
        containers = [
            {"ready": True, "state": {"terminated": {"reason": f"Reason{i:04}"}}}
            for i in range(500)
        ]
        line = self.failure([{"status": {"containerStatuses": containers}}])[1]
        self.assertIn("ready=500/500", line)
        self.assertEqual(len(line.split("reason=")[1]), 160)
        self.assertTrue(line.endswith("..."))

    def test_invalid_counters_and_nested_values_never_become_text(self):
        pod = {
            "metadata": {"name": {"private": "x"}},
            "status": {
                "phase": ["private"],
                "containerStatuses": [
                    {"restartCount": 10**500, "state": {"waiting": {"reason": ["private"]}}},
                    {"restartCount": True},
                    {"restartCount": -1},
                    {"restartCount": 2},
                ],
            },
        }
        lines = self.failure(
            [pod], {"status": {"readyReplicas": 10**500, "updatedReplicas": ["private"]}}
        )
        self.assertIn("ready=unavailable", lines[0])
        self.assertIn("restarts=2", lines[1])
        self.assertNotIn("private", "".join(lines))

    def test_deep_diagnostic_json_preserves_rollout_error(self):
        failure = ValueError("expired")
        with (
            patch.object(status.local_kind, "run", side_effect=[failure, "{}", "[" * 5000]),
            redirect_stdout(io.StringIO()),
            self.assertRaisesRegex(ValueError, "did not complete") as raised,
        ):
            status.wait_for_workload(["kubectl"], "deployment", "argocd-server")
        self.assertIs(raised.exception.__cause__, failure)

    def test_pinned_cli_retains_failure_status_outside_the_checkout(self):
        namespace = json.dumps(argocd.load_yaml(argocd.ROOT / argocd.BOOTSTRAP / "namespace.yaml"))
        pod = {"metadata": {"name": "https://operator:private@host"}}
        pods = json.dumps({"items": [pod] * 13})
        for action in ("bootstrap", "health"):
            setup = [namespace, "", namespace] if action == "bootstrap" else [namespace]
            with (
                self.subTest(action=action),
                TemporaryDirectory() as root,
                chdir(root),
                patch.object(status.local_kind, "execute"),
                patch.object(
                    status.local_kind,
                    "run",
                    side_effect=[*setup, ValueError("expired"), "{}", pods],
                ),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(argocd.main([action, "--execute", "--state-root", root]), 1)
                text = output.getvalue()
                self.assertIn("Omitted 3 Pod summaries", text)
                self.assertIn("argocd-applicationset-controller did not complete", text)
                self.assertNotIn("operator", text)
                self.assertNotIn("private", text)
