from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.kube.objects import reference
from scripts.providers.local_kind import runtime
from scripts.providers.local_kind.minimal_demo.delegation import cli, policy
from scripts.providers.local_kind.profile import RegisteredKindTarget


class LaunchGateReconciliationTests(unittest.TestCase):
    def test_interrupted_activation_reconciles_read_only_against_original_grants_and_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            self.reconcile_attempt(Path(directory))

    def reconcile_attempt(self, directory: Path) -> None:
        target = RegisteredKindTarget(
            "qual-demo",
            "provider-sandbox",
            registration="qual-demo/sandbox",
            kube_system_uid="cluster-uid",
            provider_revision="a" * 40,
            evidence=directory,
            kubeconfig=directory / "kubeconfig",
        )
        operation = cli.qualification_operation(
            target,
            "probe@sha256:" + "1" * 64,
            observer={"kind": "User", "name": "deployment-observer"},
            launch_window_seconds=120,
        )
        namespace = operation.namespace
        close_at = "2026-03-10T12:02:00Z"
        observer = {"uid": "observer-binding-uid", "creationTimestamp": "2026-03-10T12:00:00Z"}
        launcher = {"uid": "launcher-binding-uid", "creationTimestamp": "2026-03-10T12:00:20Z"}
        readiness = {
            "nonce": "d" * 64,
            "incarnation": "cluster-uid",
            "namespace": namespace,
            "name": operation.name,
            "operationDigest": operation.digest,
            "observer": {
                "apiGroup": "rbac.authorization.k8s.io",
                "kind": "User",
                "name": "deployment-observer",
            },
            "emptyListResourceVersion": "251",
            "initialBookmark": {
                "type": "BOOKMARK",
                "object": {
                    "metadata": {
                        "resourceVersion": "301",
                        "annotations": {"k8s.io/initial-events-end": "true"},
                    }
                },
            },
        }
        acknowledgment = json.dumps(readiness, sort_keys=True, separators=(",", ":")).encode()
        annotation = "sha256:" + hashlib.sha256(acknowledgment).hexdigest()
        observed_key = ("RoleBinding", operation.observer_binding, namespace)
        launch_key = ("RoleBinding", operation.launcher, namespace)
        marker = f"{target.consumer}-{operation.launcher}-job-marker"
        policy_key = ("ValidatingAdmissionPolicy", marker, None)
        desired = {
            reference(item): item
            for item in policy.render(target, operation, launch_cutoff=close_at)
        }
        active = desired[launch_key]
        active["metadata"]["annotations"] = {"k8s-infrastructure.io/launch-activation": annotation}
        receipt = {
            "format": "registered-kind-delegation.v1",
            "consumer": target.consumer,
            "name": target.name,
            "context": target.context,
            "profile": "kind-baseline",
            "target": "qual-demo/sandbox",
            "incarnation": "cluster-uid",
            "operationDigest": operation.digest,
            "providerRevision": "a" * 40,
            "observer": {
                "subject": readiness["observer"],
                "roleBinding": operation.observer_binding,
            },
            "lastCompletedPhase": "activation-intent",
            "outcome": "failed",
            "launchGate": {
                "durationSeconds": 120,
                "observerBinding": observer,
                "cutoff": close_at,
                "readiness": readiness,
                "readinessVerifiedAt": "2026-03-10T12:00:17Z",
                "activationIntent": {
                    "binding": active,
                    "cutoff": close_at,
                    "verifiedAt": "2026-03-10T12:00:19Z",
                },
            },
        }
        journal = directory / f"{target.name}.delegation-configure-{operation.launcher}.json"
        journal.write_text(json.dumps(receipt), encoding="utf-8")
        journal.chmod(0o600)
        desired[observed_key]["metadata"].update(observer)
        active["metadata"].update(launcher)
        for key, item in desired.items():
            if key[0] == "ValidatingAdmissionPolicy":
                item["metadata"]["generation"] = 1
                item["status"] = {"observedGeneration": 1, "typeChecking": {}}

        def kubernetes(_target, args, *, input_data=None):
            command = args[6:]
            if command[:3] == ["get", "namespace", "kube-system"]:
                return json.dumps({"metadata": {"uid": "cluster-uid"}})
            if command[:5] == ["-n", namespace, "get", "job", operation.name]:
                return ""
            self.assertEqual(command[:3], ["get", "-f", "-"], "Reentry mutated Kubernetes")
            assert input_data is not None
            requested = json.loads(input_data)["items"]
            return json.dumps(
                {
                    "items": [
                        desired[key] for item in requested if (key := reference(item)) in desired
                    ]
                }
            )

        with patch.object(runtime, "command", side_effect=kubernetes):
            handoff = cli.configure_recorded(target, operation, "cluster-uid")
            self.assertEqual(handoff["outcome"], "reconciled")
            self.assertEqual(handoff["launchGate"]["cutoff"], close_at)
            self.assertFalse(handoff["launchGate"]["handoffReady"])
            self.assertEqual(handoff["launchGate"]["launcherBinding"]["uid"], launcher["uid"])
            self.assertEqual(handoff["launchGate"]["emptyListResourceVersion"], "251")
            self.assertEqual(handoff["launchGate"]["initialBookmarkResourceVersion"], "301")
            self.assertNotIn("nonce", handoff["launchGate"])
            saved = journal.read_bytes()
            for rejected in ("2026-03-10T12:00:19Z", close_at):
                with (
                    self.subTest(rejected=rejected),
                    patch.object(
                        cli,
                        "attempt_job",
                        return_value={
                            "metadata": {"uid": "job-uid", "creationTimestamp": rejected}
                        },
                    ),
                    self.assertRaisesRegex(ValueError, "outside the reviewed launch window"),
                ):
                    cli.configure_recorded(target, operation, "cluster-uid")
            self.assertEqual(journal.read_bytes(), saved)
            policy_document = desired.pop(policy_key)
            with self.assertRaisesRegex(ValueError, "capability object is missing"):
                cli.configure_recorded(target, operation, "cluster-uid")
            desired[policy_key] = policy_document
            active["metadata"]["uid"] = "replacement-launcher-binding"
            with self.assertRaisesRegex(ValueError, "original launcher RoleBinding was replaced"):
                cli.configure_recorded(target, operation, "cluster-uid")
            self.assertEqual(journal.read_bytes(), saved)

            active["metadata"].update(launcher)
            with patch.object(
                cli,
                "attempt_job",
                return_value={
                    "metadata": {
                        "uid": "job-uid",
                        "creationTimestamp": launcher["creationTimestamp"],
                    }
                },
            ):
                handoff = cli.configure_recorded(target, operation, "cluster-uid")
            self.assertEqual(handoff["launchGate"]["jobUID"], "job-uid")
