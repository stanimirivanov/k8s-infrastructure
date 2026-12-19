"""Check persistence evidence against identity changes and partial failure."""

import json
import unittest
from unittest.mock import Mock, patch

from src.k8s_infrastructure_qualification import database as evidence


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.target = Mock(consumer="neutral")
        self.target.name = "neutral-local"
        self.kube = Mock()
        self.create = Mock()
        self.probes = evidence.Probes(
            self.kube, self.create, lambda: "postgres", lambda: "probe", "local-retained"
        )
        self.checks = evidence.Qualification(
            self.probes,
            Mock(return_value={"controllerReadiness": "observed"}),
            Mock(),
            Mock(),
            Mock(),
        )

    def test_delete_requires_uid_before_kubectl(self):
        for uid in (None, "", 42):
            with self.subTest(uid=uid), self.assertRaisesRegex(ValueError, "resource UID"):
                self.probes.uid_delete(self.target, {"metadata": {"uid": uid}})
        self.kube.assert_not_called()

    def test_replaced_claim_refuses_mount(self):
        self.create.side_effect = lambda _, item: (
            item | {"metadata": item["metadata"] | {"uid": "created"}}
        )
        self.kube.return_value = json.dumps({"metadata": {"uid": "replaced"}})
        with self.assertRaisesRegex(ValueError, "identity differs"):
            self.checks.retention(self.target, "neutral-db", "marker")
        self.assertEqual(self.create.call_count, 2)
        self.assertEqual(self.kube.call_count, 1)

    def test_primary_must_change_uid_before_timeout(self):
        self.kube.side_effect = [
            "",
            json.dumps({"status": {"currentPrimary": "primary", "readyInstances": 1}}),
            json.dumps({"metadata": {"uid": "old"}}),
        ]
        with (
            patch("time.sleep"),
            patch("time.monotonic", side_effect=[0, 1, 301]),
            self.assertRaisesRegex(ValueError, "readiness"),
        ):
            self.probes.primary(self.target, "neutral-db", different_uid="old")

    def test_bound_volume_needs_exact_class_and_claimant(self):
        claim = bound("data", "original")
        for field, value in [("storageClassName", "standard"), ("accessModes", ["ReadWriteMany"])]:
            with (
                patch.dict(claim["spec"], {field: value}),
                self.assertRaisesRegex(ValueError, "retained class"),
            ):
                self.probes.bound_volume(self.target, claim, node=NODE)
        self.kube.assert_not_called()
        self.kube.return_value = json.dumps(volume(claim))
        for node, uid in [("other", "original"), (NODE, "replacement")]:
            with (
                patch.dict(claim["metadata"], {"uid": uid}),
                self.assertRaisesRegex(ValueError, "identity"),
            ):
                self.probes.bound_volume(self.target, claim, node=node)

    def test_reserved_volume_is_verified_after_rebind(self):
        for failure, reason in [
            ("replaced", "volume identity"),
            ("lost", "lost its neutral marker"),
            ("", ""),
        ]:
            with self.subTest(failure):
                self.exercise_rebind(failure, reason)

    def exercise_rebind(self, failure, reason):
        objects = {}
        events = []

        def create(_, item):
            name = item["metadata"]["name"]
            created = item | {"metadata": item["metadata"] | {"uid": name + "-uid"}}
            if item["kind"] == "PersistentVolumeClaim":
                created = bound(name, name + "-uid")
            objects[name] = created
            events.append(name)
            return created

        def kube(_, args, **kw):
            if args[0] == "patch":
                events.append("reserve")
                operations = json.loads(args[-1])
                self.assertEqual(
                    [op["value"] for op in operations[:3]],
                    ["pv-uid", "retention-data-uid", "Released"],
                )
                self.assertEqual(operations[-1]["value"]["uid"], "retained-read-uid")
                self.assertEqual(operations[-1]["op"], "replace")
            elif args[:2] == ["get", "pv"]:
                current = objects.get("retained-read", objects["retention-data"])
                pv = volume(current)
                if failure == "replaced" and "reserve" in events:
                    pv["metadata"]["uid"] = "different"
                return json.dumps(pv)
            elif "get" in args:
                return json.dumps(objects[args[4]])
            elif "exec" in args:
                self.assertIn("retention-probe-uid", args)
                return "bad" if failure == "lost" else "marker"
            elif "delete" in args:
                self.assertIn(
                    json.loads(kw["input_data"])["preconditions"]["uid"],
                    ["retention-probe-uid", "neutral-consumer-instance-uid"],
                )
            return ""

        self.create.side_effect = create
        self.kube.side_effect = kube
        if reason:
            with self.assertRaisesRegex(ValueError, reason):
                self.checks.retention(self.target, NS, "marker")
        else:
            result = self.checks.retention(self.target, NS, "marker")
            self.assertEqual(result["volumeUID"], "pv-uid")
            self.assertEqual(set(result), {"ownerAndPVCDeletion", "volumeUID"})
        self.assertLess(events.index("retained-read"), events.index("reserve"))

    def test_partial_restart_or_failed_readback_cannot_produce_a_verdict(self):
        for failure, reason in [
            ("foreign", "ownership"),
            ("claim", "identity differs"),
            ("volume", "replacement identity"),
            ("restart", "restart lost"),
            ("operator", "removal lost"),
            ("", ""),
        ]:
            with self.subTest(failure):
                self.restart(failure, reason)

    def restart(self, failure, reason):
        cluster = {
            "metadata": {"name": "neutral-postgres", "uid": "cluster"},
            "status": {"currentPrimary": "primary", "readyInstances": 1},
        }
        self.create.return_value = cluster
        pod: dict = {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {
                "name": "primary",
                "namespace": NS,
                "uid": "old",
                "ownerReferences": [{"uid": "other" if failure == "foreign" else "cluster"}],
            },
            "status": {"conditions": [{"type": "Ready", "status": "True"}]},
            "spec": {"volumes": [{"persistentVolumeClaim": {"claimName": "primary"}}]},
        }
        claim = bound("primary", "database")
        deleted = []
        marker = []

        def kube(_, args, *items, **kwargs):
            if "get" in args:
                if args[0] == "get":
                    pv = volume(claim)
                    if deleted and failure == "volume":
                        pv["metadata"]["uid"] = "replacement"
                    return json.dumps(pv)
                kind = args[3]
                if kind == "namespace":
                    return ""
                if kind == "pvc" and deleted and failure == "claim":
                    return json.dumps(bound("primary", "changed"))
                return json.dumps(
                    {"pod": pod, "pvc": claim, "clusters.postgresql.cnpg.io": cluster}[kind]
                )
            if "exec" in args:
                self.assertIn(pod["metadata"]["uid"], args)
                if "INSERT" in args[-1]:
                    marker.append(args[-1].split("'")[1])
                if (failure == "restart" and len(deleted) == 1) or (
                    failure == "operator" and len(deleted) == 2
                ):
                    return "missing"
                return marker[0]
            if "delete" in args:
                deleted.append(json.loads(kwargs["input_data"])["preconditions"]["uid"])
                pod["metadata"]["uid"] = "new"
            return ""

        self.kube.side_effect = kube
        operator = {
            "kind": "Deployment",
            "apiVersion": "apps/v1",
            "metadata": {
                "name": "cnpg-controller-manager",
                "uid": "operator",
                "namespace": "cnpg-system",
            },
        }
        apply = Mock()
        health = Mock(
            return_value={
                "controllerReadiness": "observed",
                "backupIntegration": {"backupRestore": "consumer drill required"},
            }
        )
        checks = evidence.Qualification(
            self.probes, health, Mock(), lambda _: (operator, operator), apply
        )
        with (
            patch.object(evidence.Probes, "admission"),
            patch.object(
                evidence.Qualification, "retention", return_value={"volumeUID": "retained"}
            ) as retention,
        ):
            if reason:
                with self.assertRaisesRegex(ValueError, reason):
                    checks.qualify(self.target)
                retention.assert_not_called()
                apply.assert_not_called()
                self.assertEqual(health.call_count, 1)
                return
            result = checks.qualify(self.target)
        self.assertEqual(deleted, ["old", "operator"])
        apply.assert_called_once_with(self.target, [operator])
        self.assertEqual(health.call_count, 2)
        self.assertEqual(result["dataRetention"], "observed")
        self.assertEqual(result["backupIntegration"]["backupRestore"], "consumer drill required")
        self.assertIn("backup execution unqualified", result["pluginAPI"])


NODE = "neutral-local-worker"
NS = "neutral-database-qual"


def bound(name, uid):
    return {
        "metadata": {"name": name, "namespace": NS, "uid": uid},
        "status": {"phase": "Bound"},
        "spec": {
            "storageClassName": "local-retained",
            "volumeName": "pv",
            "accessModes": ["ReadWriteOnce"],
        },
    }


def volume(claim):
    expression = {"key": "kubernetes.io/hostname", "operator": "In", "values": [NODE]}
    return {
        "metadata": {"name": "pv", "uid": "pv-uid"},
        "status": {"phase": "Bound"},
        "spec": {
            "claimRef": claim["metadata"],
            "persistentVolumeReclaimPolicy": "Retain",
            "storageClassName": "local-retained",
            "accessModes": ["ReadWriteOnce"],
            "nodeAffinity": {
                "required": {"nodeSelectorTerms": [{"matchExpressions": [expression]}]}
            },
        },
    }
