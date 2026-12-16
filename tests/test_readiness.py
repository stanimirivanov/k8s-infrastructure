"""Recorded observations through the selected local-kind command boundary."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.capabilities.delegated_argo import qualification
from scripts.capabilities.delegated_argo.config import Delegation
from scripts.capabilities.network import qualification as gateway
from scripts.capabilities.network import runtime as network
from scripts.providers.local_kind import runtime
from scripts.providers.local_kind.profile import Target


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.target = Target("consumer-a", "local-engine", root, "isolated-argo-local")
        self.delegation = Delegation("consumer-a", ("consumer-a-apps",), (qualification.FIXTURE,))
        self.command = self.enterContext(patch.object(runtime, "run"))
        self.sleep = self.enterContext(patch("time.sleep"))

    def test_workflow_refuses_deletion_or_replacement_between_reads(self):
        for observation in ("uid|deleting|Succeeded", "new||Succeeded", "private text"):
            with self.subTest(observation=observation):
                self.command.side_effect = ["uid||Running", observation]
                with self.assertRaisesRegex(ValueError, "identity"):
                    qualification.wait_workflow(self.target, self.delegation)

    def test_on_delete_requires_current_two_node_evidence_and_stable_uid(self):
        item = {
            "kind": "DaemonSet",
            "metadata": {"name": "cilium"},
            "spec": {"updateStrategy": {"type": "OnDelete"}},
        }
        status = dict(
            observedGeneration=3,
            desiredNumberScheduled=2,
            currentNumberScheduled=2,
            numberReady=2,
            numberAvailable=2,
            updatedNumberScheduled=2,
        )
        metadata = dict(generation=3, uid="original")
        ready = json.dumps(dict(metadata=metadata, status=status))
        self.command.side_effect = [
            json.dumps(dict(metadata=metadata, status=status | {key: 1}))
            for key in (*status, "numberMisscheduled")
        ] + [ready]
        network.wait_controller(self.target, item)
        self.assertEqual(self.command.call_count, 8)
        for change in ({"uid": "other"}, {"deletionTimestamp": "now"}):
            self.command.side_effect = [
                json.dumps(dict(metadata=metadata)),
                json.dumps(dict(metadata=metadata | change, status=status)),
            ]
            with self.assertRaisesRegex(ValueError, "identity"):
                network.wait_controller(self.target, item)

    def test_rollout_has_one_bounded_target_specific_command(self):
        item = {"kind": "Deployment", "metadata": {"name": "operator", "namespace": "system"}}
        network.wait_controller(self.target, item)
        self.command.assert_called_once()
        self.assertLessEqual(self.command.call_args.kwargs["timeout"], 300)
        self.assertEqual(
            self.command.call_args.args[0],
            [
                "kubectl",
                "--kubeconfig",
                str(self.target.path("kubeconfig")),
                "--context",
                self.target.context,
                "--request-timeout=30s",
                "-n",
                "system",
                "rollout",
                "status",
                "deployment/operator",
                "--timeout=300s",
            ],
        )

    def test_workflow_timeout_never_retries_or_accepts_a_late_success(self):
        with patch("time.monotonic") as clock:

            def delayed(*args, **kwargs):
                clock.return_value = 300.0
                return "uid||Succeeded"

            clock.return_value = 0.0
            self.command.side_effect = delayed
            with self.assertRaisesRegex(ValueError, "300s"):
                qualification.wait_workflow(self.target, self.delegation)
            self.command.assert_called_once()
            self.sleep.assert_not_called()

    def test_on_delete_timeout_and_malformed_output_do_not_leak_or_retry(self):
        item = {
            "kind": "DaemonSet",
            "metadata": {"name": "cilium"},
            "spec": {"updateStrategy": {"type": "OnDelete"}},
        }
        self.command.return_value = "private text"
        with self.assertRaisesRegex(ValueError, "^Invalid DaemonSet observation; output withheld$"):
            network.wait_controller(self.target, item)
        self.command.reset_mock()
        self.command.return_value = json.dumps(dict(metadata=dict(uid="uid", generation=3)))
        with patch("time.monotonic") as clock:
            clock.return_value = 0.0
            self.sleep.side_effect = lambda _: setattr(clock, "return_value", 300.0)
            with self.assertRaisesRegex(TimeoutError, "two available Pods"):
                network.wait_controller(self.target, item)
            self.command.assert_called_once()

    def test_outer_deadline_and_command_refusal_are_final(self):
        self.command.side_effect = runtime.CommandFailure("kubectl failed")
        with runtime.deadline(10), self.assertRaisesRegex(ValueError, "kubectl failed"):
            qualification.wait_workflow(self.target, self.delegation)
        self.command.assert_called_once()
        self.assertLessEqual(self.command.call_args.kwargs["timeout"], 10)
        self.assertEqual(
            self.command.call_args.args[0][:10],
            [
                "kubectl",
                "--kubeconfig",
                str(self.target.path("kubeconfig")),
                "--context",
                self.target.context,
                "--request-timeout=30s",
                "-n",
                self.delegation.managed,
                "get",
                "workflow",
            ],
        )
        self.sleep.assert_not_called()

    def test_route_needs_every_matching_parent_at_the_current_generation(self):
        current = dict(type="Accepted", status="True", observedGeneration=2)
        self.command.side_effect = [
            json.dumps(
                dict(
                    metadata=dict(generation=2),
                    status=dict(
                        parents=[dict(conditions=[current]), dict(conditions=[current | change])]
                    ),
                )
            )
            for change in (dict(observedGeneration=1), dict(status="False"), {})
        ]
        gateway.wait_condition(self.target, "sample", "httproute", "echo", "Accepted", "True")
        self.assertEqual(self.command.call_count, 3)
