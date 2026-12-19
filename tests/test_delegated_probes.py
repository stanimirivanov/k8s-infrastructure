"""Check authorization and execution without a live API."""

import json
import unittest
from unittest.mock import Mock

from src.k8s_infrastructure_provider import delegated_argo as provider
from src.k8s_infrastructure_provider.runtime import CommandFailure
from src.k8s_infrastructure_qualification import delegated_argo as probes


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.target = Mock(consumer="sample")
        self.delegation = provider.Delegation("sample", ("sample-apps",), (probes.FIXTURE,))
        self.kube = Mock()
        self.health = Mock(return_value={})
        self.runner = Mock()
        self.checks = probes.Qualification(
            self.kube, self.health, lambda _: self.runner, lambda: "v4.1.5"
        )

    def test_only_selected_policy_denials_count(self):
        for reason in [None, ("quota", "other"), ("admission", "other-argo-submission")]:
            self.kube.side_effect = [CommandFailure("unexpected", denial=reason), ""]
            with self.assertRaisesRegex(ValueError, "unexpected"):
                self.checks.admission_checks(self.target, self.delegation)

    def api(self, target, args, items=None):
        self.assertIs(target, self.target)
        if items and items[0]["kind"] == "SubjectAccessReview":
            spec = items[0]["spec"]
            attributes = spec["resourceAttributes"]
            allowed = (
                spec["user"].split(":")[-1],
                attributes["namespace"],
                attributes["resource"],
                attributes["verb"],
            ) in {
                ("release-releaser", "sample-releases", "workflows", "create"),
                ("release-approver", "sample-releases", "workflows", "patch"),
                ("release-viewer", "sample-releases", "workflows", "get"),
                ("release-executor", "sample-releases", "workflowtaskresults", "create"),
                ("generic-garbage-collector", "sample-releases", "workflows", "patch"),
                ("argocd-application-controller", "sample-apps", "deployments", "create"),
            }
            return json.dumps({"items": [{"status": {"allowed": allowed}}]})
        if "create" in args and "--dry-run=server" in args:
            if items == [probes.submission(self.delegation)]:
                self.controls += 1
                return "workflow/valid"
            raise self.denied
        if "patch" in args:
            change = json.loads(args[-1])
            if "release-approver" in args[0]:
                self.assertEqual(change["metadata"]["uid"], self.created)
                self.assertIn(
                    "k8s-infrastructure.io/approved-by", change["metadata"]["annotations"]
                )
                self.assertEqual("--dry-run=server" in args, "entrypoint" in change["spec"])
            if "entrypoint" in change["spec"]:
                raise self.denied
            self.assertEqual(change["spec"], {"suspend": False})
            self.assertIn("release-approver", args[0])
            self.approved = change["metadata"]["annotations"]
            return ""
        if "create" in args:
            assert items is not None
            if items[0]["kind"] == "WorkflowTemplate":
                self.assertEqual(items[0]["spec"]["serviceAccountName"], "release-executor")
                return ""
            self.submitted = items[0]["metadata"]["annotations"]
            return self.created
        if "pods" in args:
            return self.account
        if args[-1] == "json":
            return json.dumps(
                {
                    "metadata": {"uid": self.uid, "annotations": self.submitted | self.approved},
                    "status": {"phase": self.phase},
                }
            )
        self.assertTrue("restart" in args or args[-1] == "name")
        return ""

    def prepare(self):
        self.kube.side_effect = self.api
        self.controls = 0
        self.created = self.uid = "original"
        self.phase = "Succeeded"
        self.account = "release-executor"
        self.denied = CommandFailure("denied", denial=("admission", "sample-argo-submission"))

    def test_submit_approve_and_execute_are_distinct(self):
        self.prepare()
        result = self.checks.qualify(self.target, self.delegation)
        self.assertEqual(result["authorizationCases"], 18)
        self.assertEqual(result["admissionOverrideDenials"], 14)
        self.assertEqual(self.controls, 12)
        self.runner.workflow.assert_called_once_with(
            "sample-releases", "provider-i02-qualification"
        )
        self.runner.rollout.assert_called_once_with(
            "sample-workflow-system", "deployment/workflow-controller"
        )

    def test_identity_and_terminal_failure_stop_before_evidence(self):
        for field, value, reason in [
            ("uid", "other", "identity"),
            ("phase", "Error", "terminal"),
            ("account", "argo", "minimal identity"),
            ("created", "", "identity"),
        ]:
            self.prepare()
            setattr(self, field, value)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, reason):
                self.checks.qualify_owner_workflow(self.target, self.delegation)

    def test_incomplete_or_unexpected_authorization(self):
        for response in [
            '{"items":[]}',
            '{"status":{"evaluationError":"no"}}',
            '{"status":{"allowed":false}}',
        ]:
            self.kube.return_value = response
            with self.assertRaisesRegex(ValueError, "[Aa]uthorization"):
                self.checks.permission_checks(self.target, self.delegation)
        with self.assertRaisesRegex(ValueError, "accepted"):
            self.checks.admission_checks(self.target, self.delegation)
        foreign = provider.Delegation("other", ("other-apps",), ("unrelated",))
        with self.assertRaisesRegex(ValueError, "explicit"):
            self.checks.qualify(self.target, foreign)
        with self.assertRaisesRegex(ValueError, "explicit"):
            self.checks.qualify_owner_workflow(self.target, foreign)
        self.health.assert_not_called()
