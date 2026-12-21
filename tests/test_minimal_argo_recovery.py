"""Refuse competing controllers, unsafe target state and drift during recovery."""

import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from scripts.kubernetes import reference
from scripts.providers.local_kind.minimal_demo.argo import cli as argo
from tests.test_minimal_argo import LifecycleFixture


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.cluster = self.enterContext(LifecycleFixture())
        self.cluster.started(initializer=True)
        self.target = self.cluster.target
        self.delegation = self.cluster.delegation
        self.redis = self.cluster.workloads["argocd-redis"]

    def test_bad_lists_and_foreign_owners_stop_observation(self):
        with patch.object(argo, "kube", return_value='{"kind":"List","items":"bad"}'):
            with self.assertRaisesRegex(ValueError, "exact Kubernetes list"):
                self.cluster.invoke("status")
            with self.assertRaisesRegex(ValueError, "Pod list"):
                argo.live_worker_pods(self.target)
            with self.assertRaisesRegex(ValueError, "unexpected resource"):
                argo.admit_pod(self.target, self.redis)
        with patch.object(
            argo, "kube", return_value=json.dumps({"kind": "List", "items": [self.redis]})
        ):
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                self.cluster.invoke("status")
            with self.assertRaisesRegex(ValueError, "Unexpected Pod ownership"):
                argo.controller_pods(self.target, self.delegation, self.cluster.workloads)
        del self.cluster.workloads["argocd-redis"]
        with self.assertRaisesRegex(ValueError, "inventory changed"):
            self.cluster.invoke("status")

    def test_worker_accounting_and_unassigned_pods(self):
        pod = self.cluster.pod(self.redis)
        pod["metadata"]["namespace"] = "kube-system"
        pod["status"]["phase"] = "Pending"
        other = deepcopy(pod)
        other["spec"]["nodeName"] = "control-plane"
        done = deepcopy(pod)
        done["status"]["phase"] = "Succeeded"
        self.cluster.worker_pods = [other, done, pod]
        self.assertIn(pod, argo.live_worker_pods(self.target))
        self.assertNotIn(done, argo.live_worker_pods(self.target))
        argo.check_worker_fit(self.target)
        pod["spec"]["ephemeralContainers"] = [{}]
        with self.assertRaisesRegex(ValueError, "Ephemeral"):
            argo.check_worker_fit(self.target)
        del pod["spec"]["nodeName"]
        with self.assertRaisesRegex(ValueError, "Unassigned"):
            argo.live_worker_pods(self.target)

    def test_application_identity_and_pending_operations(self):
        app = {"metadata": {"uid": "app"}, "spec": {"project": "test"}}
        self.cluster.applications = [app]
        digest = argo.reviewed_applications(self.target, self.delegation)
        app["spec"]["project"] = "changed"
        with self.assertRaisesRegex(ValueError, "desired state changed"):
            argo.check_restore_preconditions(self.target, self.delegation, digest)
        self.cluster.applications.append(app)
        with self.assertRaisesRegex(ValueError, "unique identities"):
            argo.reviewed_applications(self.target, self.delegation)
        app["operation"] = {}
        with self.assertRaisesRegex(ValueError, "in progress"):
            argo.reviewed_applications(self.target, self.delegation)

    def test_startup_wait_rejects_unexpected_replica_count(self):
        with self.assertRaisesRegex(ValueError, "intent changed"):
            argo.wait(self.target, self.delegation, self.cluster.read(), {"argocd-redis": 0})

    def test_pod_readiness_requires_matching_successful_containers(self):
        pod = self.cluster.pod(self.redis)
        status = pod["status"]
        app = status["containerStatuses"][0]
        app["ready"] = False
        self.assertFalse(argo.pod_ready(self.target, self.redis, pod))
        app["ready"] = True
        app["restartCount"] = 1
        with self.assertRaisesRegex(ValueError, "restarted"):
            argo.pod_ready(self.target, self.redis, pod)
        app["restartCount"] = 0
        status["initContainerStatuses"][0]["state"]["terminated"]["exitCode"] = 1
        self.assertFalse(argo.pod_ready(self.target, self.redis, pod))
        pods = {"redis": [pod]}
        with self.assertRaisesRegex(ValueError, "Pods changed"):
            argo.restored_initializers(self.target, pods, {"redis": []})
        with self.assertRaisesRegex(ValueError, "successful installed"):
            argo.restored_initializers(self.target, pods, {"redis": [pod["metadata"]["uid"]]})
        status["containerStatuses"] = []
        self.assertFalse(argo.pod_ready(self.target, self.redis, pod))
        pod["spec"]["nodeName"] = "other"
        with self.assertRaisesRegex(ValueError, "worker placement"):
            argo.pod_ready(self.target, self.redis, pod)

    def test_source_and_phase_guards(self):
        with self.assertRaisesRegex(ValueError, "explicit lifecycle"):
            self.cluster.invoke("install")
        with self.assertRaisesRegex(ValueError, "original request"):
            self.cluster.invoke("qualify")
        self.cluster.receipt.chmod(0o644)
        with self.assertRaises(ValueError):
            self.cluster.invoke("status")
        self.cluster.owner["phase"] = "deleted"
        with self.assertRaisesRegex(ValueError, "provisioned"):
            self.cluster.invoke("status")
        with self.assertRaisesRegex(ValueError, "Exact minimal-demo"):
            argo.operate(
                self.target,
                type(self.delegation)("other", ("other-apps",), ("template",)),
                "status",
                20,
            )
        self.assertEqual(self.cluster.patches, [])

    def test_installation_status_does_not_adopt_resources(self):
        receipt = {**self.cluster.read(), "phase": "installing"}
        del receipt["fenceUID"]
        self.assertEqual(argo.status(self.target, self.delegation, receipt)["phase"], "installing")
        for action in (argo.suspend, argo.resume):
            with self.assertRaises(ValueError):
                action(self.target, self.delegation, receipt)
        self.redis["metadata"]["uid"] = "changed"
        with self.assertRaisesRegex(ValueError, "Partial dormant"):
            argo.status(self.target, self.delegation, receipt)
        with self.cluster.install_assets(list(self.cluster.workloads.values())):
            with self.assertRaisesRegex(ValueError, "refusing to adopt"):
                argo.prepare(self.target, self.delegation, {})
            with self.assertRaisesRegex(ValueError, "namespace UIDs"):
                argo.prepare(
                    self.target, self.delegation, {**receipt, "consumerNamespaces": {"apps": "old"}}
                )

    def test_resume_rechecks_replica_intent_and_startup_checkpoint(self):
        self.cluster.invoke("suspend")
        receipt = self.cluster.read()
        with self.assertRaisesRegex(ValueError, "exact prior"):
            argo.resume(self.target, self.delegation, {**receipt, "restoreReplicas": {}})
        self.cluster.fail_scale = "argocd-repo-server"
        with self.assertRaisesRegex(ValueError, "simulated"):
            self.cluster.invoke("resume")
        interrupted = self.cluster.read()
        with self.assertRaisesRegex(ValueError, "invalid startup"):
            argo.resume(
                self.target, self.delegation, {**interrupted, "startupCompleted": ["argo-server"]}
            )
        self.cluster.fail_scale = None
        self.cluster.invoke("resume")
        self.assertEqual(1, self.cluster.patches.count(("argocd-redis", 1)))

    def test_fenced_restore_rechecks_observed_initializers_before_opening(self):
        self.cluster.invoke("suspend")
        self.cluster.invoke("resume")
        receipt = self.cluster.read()
        receipt["phase"] = "restoring-admission"
        history = receipt["history"]
        with self.assertRaisesRegex(ValueError, "initializer evidence"):
            argo.resume(
                self.target,
                self.delegation,
                {**receipt, "history": {**history, "restoredInitializers": []}},
            )
        self.assertTrue(self.cluster.fences_closed)
        self.assertEqual("running", argo.resume(self.target, self.delegation, receipt)["phase"])
        self.assertFalse(self.cluster.fences_closed)
        argo.suspend(self.target, self.delegation, {**receipt, "phase": "restoring-admission"})
        self.assertTrue(self.cluster.fences_closed)

    def test_support_anchors_pin_identity_and_immutable_data(self):
        config = argo.minimal_argo_fence.documents_for(self.delegation)[0]
        config["metadata"]["uid"] = "config"
        with patch.object(argo.delegated_argo_runtime, "read_resources", return_value={}) as read:
            with self.assertRaisesRegex(ValueError, "missing"):
                argo.governing_anchors(self.target, [config])
            read.return_value = {reference(config): config}
            anchors = argo.governing_anchors(self.target, [config])
            receipt = {**self.cluster.read(), "governingSupport": anchors}
            argo.verify_governing_support(self.target, self.delegation, receipt)
            with self.assertRaisesRegex(ValueError, "configuration"):
                argo.check_installed_document(config, {**config, "immutable": True})
            with self.assertRaisesRegex(ValueError, "namespace UIDs"):
                argo.verify_governing_support(
                    self.target, self.delegation, {**receipt, "consumerNamespaces": {"x": "y"}}
                )
            anchors[0]["resource"]["kind"] = "Secret"
            with self.assertRaisesRegex(ValueError, "Invalid Argo"):
                argo.verify_governing_support(self.target, self.delegation, receipt)
        with self.assertRaisesRegex(ValueError, "fence identity"):
            argo.status(self.target, self.delegation, {**receipt, "fenceUID": "changed"})

    def test_partial_install_preserves_existing_support_and_waits_for_crds(self):
        documents = list(self.cluster.workloads.values())
        self.cluster.workloads = {}
        self.cluster.receipt.unlink()
        config = argo.minimal_argo_fence.documents_for(self.delegation)[0]
        config["metadata"]["uid"] = "old-config"
        resources = {reference(config): config}
        crd = {"kind": "CustomResourceDefinition", "metadata": {"name": "workflows.argoproj.io"}}
        namespace = {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {"name": "new-namespace", "labels": {}, "uid": "new"},
        }
        role = {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "Role",
            "metadata": {"name": "new-role", "labels": {}, "uid": "role"},
        }
        created = []

        def kube(target, command, *args, **kwargs):
            if command[0] == "wait":
                self.assertIn("crd/workflows.argoproj.io", command)
                created.append("wait")
                return ""
            if command[0] == "create" and args[0][0]["kind"] not in {"Deployment", "StatefulSet"}:
                for item in args[0]:
                    created.append(item["kind"])
                    resources[reference(item)] = item
                return ""
            return self.cluster.command(target, command, *args, **kwargs)

        with (
            self.cluster.install_assets(documents),
            patch.object(
                argo, "render", return_value=([crd], [config, namespace, role, *documents])
            ),
            patch.object(argo.delegated_argo_runtime, "inventory", return_value=dict(resources)),
            patch.object(argo.delegated_argo_runtime, "read_resources", return_value=resources),
            patch.object(argo, "kube", side_effect=kube),
        ):
            self.assertEqual(self.cluster.invoke("install")["phase"], "suspended")
            self.assertEqual(self.cluster.invoke("install")["phase"], "suspended")
        self.assertEqual(created, ["CustomResourceDefinition", "wait", "Namespace", "Role"])

    def test_dormant_install_never_replaces_recorded_objects(self):
        documents = deepcopy(list(self.cluster.workloads.values()))
        self.cluster.workloads = {}
        self.cluster.receipt.unlink()
        self.cluster.fail_create = "argocd-repo-server"
        with self.cluster.install_assets(documents):
            with self.assertRaisesRegex(ValueError, "interruption"):
                self.cluster.invoke("install")
            item = self.cluster.workloads["argocd-redis"]
            original = deepcopy(item)
            item["metadata"]["uid"] = "replacement"
            with self.assertRaisesRegex(ValueError, "Recorded dormant"):
                self.cluster.invoke("install")
            item["metadata"]["uid"] = ""
            with self.assertRaisesRegex(ValueError, "does not belong"):
                argo.check_dormant_workload(original, item, None)
            self.cluster.workloads = {"unexpected": original}
            original["metadata"]["name"] = "unexpected"
            with self.assertRaisesRegex(ValueError, "Unexpected Argo workload"):
                self.cluster.invoke("install")
            self.cluster.workloads = {}
            with self.assertRaisesRegex(ValueError, "refusing replacement"):
                self.cluster.invoke("install")
        with self.assertRaisesRegex(ValueError, "inventory differs"):
            argo.minimal_argo_assets.controller_documents(self.delegation, documents[:-1])

    def test_cli_rejects_bad_deadlines_and_cycle_only_flags(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        delegation = self.target.directory / "delegation.json"
        delegation.write_text(
            json.dumps(
                {
                    "consumer": self.target.consumer,
                    "workloadNamespaces": ["qual-argo-apps"],
                    "approvedTemplates": ["qual-template"],
                }
            )
        )
        args = [
            "status",
            "--consumer",
            self.target.consumer,
            "--delegation",
            str(delegation),
            "--state-root",
            str(self.target.directory.parent),
            "--docker-context",
            "default",
        ]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(argo.main([*args, "--timeout-seconds", "901"]), 1)
        self.assertIn("10 to 900", out.getvalue())
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as exc:
            argo.main([*args, "--cycle-digest", "unknown"])
        self.assertEqual(exc.exception.code, 2)
        self.assertIn("only available for cycle", errors.getvalue())
