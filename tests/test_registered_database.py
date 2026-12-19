"""Replay the registered database path with reviewed assets and a disposable API fixture."""

import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from scripts.providers.local_kind.minimal_demo.network import owner_uid
from src.k8s_infrastructure_provider import database as provider
from src.k8s_infrastructure_provider import reference
from src.k8s_infrastructure_provider.isolated import Target
from src.k8s_infrastructure_qualification import database as qualification
from tests.test_database_persistence import bound, volume

ROOT = Path(__file__).resolve().parents[1]
NETWORK = ROOT / "clusters/local-kind/isolated-network-local/releases.json"


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        self.target = Target(
            "perfeng-checkout", "local-engine", ROOT, "isolated-network-local", 18455
        )
        self.assets = provider.Assets(ROOT)
        self.database = Mock(assets=self.assets)
        self.timeout = Mock(return_value=37)
        self.provider = provider.Checkout(self.database, NETWORK, self.timeout)
        self.source = yaml.safe_load(
            (ROOT / "tests/fixtures/database-controllers.yaml").read_bytes()
        )
        self.download = self.enterContext(
            patch.object(
                provider.Assets, "download_bounded", return_value=self.source | {"kind-storage": []}
            )
        )

    def test_prepare_uses_selected_bytes_and_sut_placement(self):
        selected = self.provider.prepare(self.target)
        self.timeout.assert_called_once_with(180)
        self.download.assert_called_once_with(
            (ROOT / provider.compat.RELEASE_PATH).read_bytes(), timeout=37
        )
        self.assertIn("postgresql:17.", selected.postgres_image)
        self.assertEqual(selected.node, self.target.name + "-worker2")
        self.assertEqual(selected.documents[-1]["reclaimPolicy"], "Retain")
        self.assertEqual(len([d for d in selected.documents if d["kind"] == "Deployment"]), 5)

    def test_existing_database_is_never_adopted(self):
        selected = self.provider.prepare(self.target)
        probes = Mock()
        checks = qualification.Checkout(self.provider, probes, Mock(), Mock())
        self.database.inventory.return_value = {"existing": {}}
        with self.assertRaisesRegex(ValueError, "already exist"):
            checks.require_vacant(self.target, selected)
        self.database.inventory.return_value = {}
        probes.probes.get.return_value = {"metadata": {"uid": "old"}}
        with self.assertRaisesRegex(ValueError, "fixture namespace exists"):
            checks.require_vacant(self.target, selected)
        self.database.install_rendered.assert_not_called()

    def stage(self):
        self.selected = self.provider.prepare(self.target)
        self.live = {}
        self.journal = []
        self.sql = []
        self.version = "170008"
        self.marker = "12345678-1234-1234-1234-123456789abc"
        self.readback = self.marker
        self.node = self.selected.node
        self.controller_node = self.node
        self.primary = "neutral-postgres-1"
        self.pod_uid = "original-pod"
        self.claim_uid = "original-claim"
        self.claim_owner = None
        self.database.inventory.side_effect = lambda _, docs: {
            reference(d): self.live[reference(d)] for d in docs if reference(d) in self.live
        }
        self.database.verify_driver.return_value = {"capacityReserved": False}
        self.database.install_rendered.side_effect = self.install
        probes = qualification.Probes(
            self.kube, self.create, lambda: "unused", lambda: "unused", "local-retained"
        )
        self.proof = Mock(probes=probes)
        self.proof.checkout_retention.side_effect = self.rebind
        self.checks = qualification.Checkout(
            self.provider,
            self.proof,
            Mock(return_value={"outcome": "server-dry-run-accepted"}),
            owner_uid,
        )

    def install(self, target, groups, docs, capacity, *, source, record_created):
        self.assertEqual(source, {})
        for item in docs:
            created = self.create(target, item)
            record_created(created)
        return {
            "storageClass": "local-retained",
            "accessModes": ["ReadWriteOnce"],
            "reclaimPolicy": "Retain",
            "bindingMode": "WaitForFirstConsumer",
            "volumeExpansion": False,
            "private": "not-for-handoff",
        }

    def create(self, target, item):
        self.assertIs(target, self.target)
        kind, name, space = reference(item)
        uid = self.marker if kind == "Cluster" else kind + "-" + name
        actual = item | {"metadata": item["metadata"] | {"uid": uid}}
        self.live[kind, name, space] = actual
        if kind == "Cluster":
            self.assertEqual(item["spec"]["imageName"], self.selected.postgres_image)
            self.assertEqual(
                item["spec"]["affinity"]["nodeSelector"]["perfeng.io/node-type"], "sut"
            )
            actual["status"] = {"currentPrimary": self.primary, "readyInstances": 1}
        return actual

    def storage(self, name):
        uid = self.claim_uid if name == self.primary else "replacement"
        claim = bound(name, uid)
        claim["metadata"].update(
            namespace=NS, ownerReferences=[{"uid": self.claim_owner or self.marker}]
        )
        claim.update(kind="PersistentVolumeClaim", apiVersion="v1")
        claim["spec"]["volumeName"] = "pv-" + name
        pv = volume(claim)
        pv.update(kind="PersistentVolume", apiVersion="v1")
        pv["metadata"].update(name="pv-" + name, uid="volume-" + name)
        pv["spec"]["nodeAffinity"]["required"]["nodeSelectorTerms"][0]["matchExpressions"][0][
            "values"
        ] = [self.selected.node]
        return claim, pv

    def controllers(self, namespace, kind):
        values = []
        for (resource, name, space), deployment in self.live.items():
            if resource != "Deployment" or namespace != space:
                continue
            if kind == "replicasets":
                values.append(owned("rs-" + name, deployment["metadata"]["uid"]))
            else:
                pod = owned("pod-" + name, "rs-" + name)
                pod["spec"] = {
                    "nodeName": self.target.name + "-control-plane"
                    if namespace == "cert-manager"
                    else self.controller_node,
                    "containers": deployment["spec"]["template"]["spec"]["containers"],
                }
                values.append(pod)
        return {"items": values}

    def kube(self, target, args):
        self.assertIs(target, self.target)
        if args[:2] == ["get", "pv"]:
            return json.dumps(self.storage(args[2].removeprefix("pv-"))[1])
        if "exec" in args:
            self.assertIn(self.pod_uid, args)
            self.sql.append(args[-1])
            return self.version if args[-1].startswith("SHOW") else self.readback
        namespace, kind, name = args[1], args[3], args[4]
        if kind in {"replicasets", "pods"}:
            return json.dumps(self.controllers(namespace, kind))
        self.assertEqual(namespace, NS)
        if kind == "namespace":
            return json.dumps(self.live.get(("Namespace", name, None), {}))
        if kind == "clusters.postgresql.cnpg.io":
            return json.dumps(self.live["Cluster", name, namespace])
        if kind == "pod":
            pod = owned(self.pod_uid, self.marker)
            pod.update(kind="Pod", apiVersion="v1")
            pod["metadata"].update(name=name, namespace=namespace)
            pod["spec"] = {
                "nodeName": self.node,
                "containers": [{"name": "postgres", "image": self.selected.postgres_image}],
                "volumes": [{"persistentVolumeClaim": {"claimName": self.primary}}],
            }
            return json.dumps(pod)
        self.assertEqual(kind, "pvc")
        return json.dumps(self.storage(name)[0])

    def rebind(
        self, target, namespace, marker, *, node, node_selector, record_created, probe_image
    ):
        self.assertEqual((namespace, marker, node), (NS, self.marker, self.selected.node))
        self.assertEqual(node_selector, {"perfeng.io/node-type": "sut"})
        self.assertIn("@sha256:", probe_image)
        old, _ = self.storage("retention-data")
        old["metadata"]["uid"] = "deleted"
        record_created(old)
        claim, pv = self.storage("retained-read")
        record_created(claim)
        record_created(pv)
        return {
            "oldClaimUID": "deleted",
            "volumeUID": pv["metadata"]["uid"],
            "reboundClaimUID": "replacement",
        }

    def record(self, item):
        kind, name, namespace = reference(item)
        self.journal.append(
            {"kind": kind, "name": name, "namespace": namespace, "uid": item["metadata"]["uid"]}
        )

    def qualify(self):
        return self.checks.qualify(
            self.target,
            selected=self.selected,
            record_created=self.record,
            docker_host="private-engine",
        )

    def refresh(self, result):
        return self.checks.verify_installed(
            self.target, self.selected, self.journal, result, docker_host="private-engine"
        )

    def test_completed_phase_refreshes_only_observations(self):
        self.stage()
        original = self.qualify()
        self.assertEqual(original["postgres"]["serverVersionNum"], 170008)
        self.assertEqual(len(original["controllers"]), 5)
        self.assertEqual(len(self.sql), 3)
        self.assertIn(self.marker, self.sql[1])
        self.pod_uid = "restarted-pod"
        current = self.refresh(original)
        self.assertEqual(current["currentFixtureIdentities"]["postgresPodUID"], self.pod_uid)
        self.assertEqual(original["postgres"]["podUID"], "original-pod")
        self.assertTrue({"retention", "postgres"}.isdisjoint(current))
        self.assertNotIn("private-engine", json.dumps(original | current))
        self.assertNotIn("not-for-handoff", json.dumps(original | current))
        self.assertEqual(len(self.sql), 3)
        self.proof.checkout_retention.assert_called_once()
        self.database.install_rendered.assert_called_once()
        self.database.verify_driver.assert_called_with(
            self.target, [], docker_host="private-engine", worker=self.selected.node
        )

    def test_recovery_refuses_changed_claim_or_journal(self):
        self.stage()
        original = self.qualify()
        self.claim_uid = "replaced"
        with self.assertRaisesRegex(ValueError, "storage identity"):
            self.refresh(original)
        self.claim_uid = "original-claim"
        for kind in ("Deployment", "PersistentVolume", "PersistentVolumeClaim"):
            item = next(x for x in self.journal if x["kind"] == kind)
            with (
                self.subTest(kind=kind),
                patch.dict(item, uid="wrong"),
                self.assertRaisesRegex(ValueError, "private receipt"),
            ):
                self.refresh(original)
        for entry, changes in (
            (original, {"artifactPins": {}}),
            (original["controllers"]["cnpg-controller-manager"], {"deploymentUID": "other"}),
            (original["retention"], {"oldClaimUID": "other"}),
        ):
            with (
                self.subTest(changes=changes),
                patch.dict(entry, changes),
                self.assertRaisesRegex(ValueError, "private receipt"),
            ):
                self.refresh(original)
        self.journal.append(self.journal[0])
        with self.assertRaisesRegex(ValueError, "private receipt"):
            self.refresh(original)
        self.assertEqual(len(self.sql), 3)
        self.database.install_rendered.assert_called_once()

    def test_controller_outside_reviewed_namespaces_cannot_disappear_from_proof(self):
        self.stage()
        self.qualify()
        deployments = self.provider.deployments(self.target, self.selected)
        controller, _ = deployments[0]
        with (
            patch.dict(controller["metadata"], namespace="unexpected"),
            patch.object(provider.Checkout, "deployments", return_value=deployments),
            self.assertRaisesRegex(ValueError, "placement"),
        ):
            self.checks.controller_placement(self.target, self.selected)

    def test_failed_checks_never_rebind(self):
        for field, value, reason in [
            ("claim_owner", "other", "claim ownership"),
            ("version", "160004", "major"),
            ("readback", "private-result", "different marker"),
            ("node", "foreign", "SUT placement"),
            ("controller_node", "other", "placement"),
            ("marker", "not-valid", "invalid UID"),
        ]:
            with self.subTest(field=field):
                self.stage()
                setattr(self, field, value)
                with self.assertRaisesRegex(ValueError, reason) as failure:
                    self.qualify()
                self.assertNotIn("private-result", str(failure.exception))
                self.proof.checkout_retention.assert_not_called()


NS = "perfeng-checkout-database-qual"


def owned(uid, owner):
    return {
        "metadata": {"uid": uid, "ownerReferences": [{"controller": True, "uid": owner}]},
        "status": {"conditions": [{"type": "Ready", "status": "True"}]},
    }
