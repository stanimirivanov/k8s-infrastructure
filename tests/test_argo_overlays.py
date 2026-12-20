"""Check the delegated Argo renderer with local release fixtures."""

import json
import unittest
from hashlib import sha256
from unittest.mock import patch

import yaml

from scripts.capabilities.delegated_argo.config import Delegation
from scripts.capabilities.delegated_argo.render import render
from scripts.providers.local_kind.minimal_demo.argo.assets import selection
from tests.fixtures.delegated_argo import fixture_assets


class ArgoOverlayTests(unittest.TestCase):
    def test_role_loss_is_refused_before_rendering(self):
        target = Delegation("alpha", ("alpha-apps",), ("release",))
        assets = fixture_assets()
        roles = assets["workflows"]
        roles.remove(next(doc for doc in roles if doc["kind"] == "Role"))
        with patch("subprocess.run") as run, self.assertRaises(ValueError):
            render(target, assets)
        run.assert_not_called()

    def test_controller_authority_cannot_be_changed_by_the_installer(self):
        target = Delegation("alpha", ("alpha-apps",), ("release",))
        for component in ("argocd", "workflows"):
            for change in ("role", "subject", "service", "image", "application"):
                assets = fixture_assets()
                docs = assets[component]
                if change == "role":
                    docs.append({"kind": "Role", "metadata": {"name": "extra"}, "rules": []})
                if change == "subject":
                    binding = next(d for d in docs if d["kind"] == "RoleBinding")
                    binding["subjects"][0]["name"] = "foreign"
                if change == "service":
                    service = next(d for d in docs if d["kind"] == "Service")
                    service["spec"]["type"] = "LoadBalancer"
                if change == "image":
                    deployment = next(d for d in docs if d["kind"] == "Deployment")
                    deployment["spec"]["template"]["spec"]["containers"][0]["image"] = (
                        "other:latest"
                    )
                if change == "application":
                    docs.append({"kind": "Application", "metadata": {"name": "consumer"}})
                with (
                    self.subTest(component=component, change=change),
                    patch("subprocess.run") as run,
                    self.assertRaises(ValueError),
                ):
                    render(target, assets, minimal=True)
                run.assert_not_called()

    def test_shared_crd_cannot_change_scope(self):
        target = Delegation("alpha", ("alpha-apps",), ("release",))
        for group in ("argocd-apis", "workflows"):
            assets = fixture_assets()
            crd = next(
                d
                for d in assets[group]
                if d["kind"] == "CustomResourceDefinition" and d["spec"]["scope"] == "Namespaced"
            )
            crd["spec"]["scope"] = "Cluster"
            with self.subTest(group=group), self.assertRaisesRegex(ValueError, "scope"):
                render(target, assets)

    def test_two_consumers_keep_the_reviewed_install_order_and_authority(self):
        # Ordered fb4a5b6 output using the same reduced Workflow schema.
        expected = {
            ("alpha", False): "e420d544d5c95483c09abeed01b37c24317b6be23934c5c32b5fd57069290a53",
            ("alpha", True): "728dd646fda15d91485b22c41b3723959ecd7d197e646c7292c5ae66c18d6462",
            ("beta", False): "4952e9cf43cf1a0e3017f2f4be6926801622b0c3ad7a526adc564aa9e34ae1b5",
            ("beta", True): "7f025294069ee1d034991c429af1d1403854d48737af4393a4f01092c76d114d",
        }
        assets = fixture_assets()
        for (consumer, minimal), baseline in expected.items():
            target = Delegation(consumer, (consumer + "-apps", consumer + "-ops"), ("release",))
            with self.subTest(consumer=consumer, minimal=minimal):
                shared, docs = render(target, assets, networking=minimal, minimal=minimal)
                self.assertEqual(len(shared), 12)
                self.assertEqual(
                    sha256(json.dumps(docs, sort_keys=True).encode()).hexdigest(), baseline
                )
                images = set()
                for doc in docs:
                    meta = doc["metadata"]
                    self.assertNotEqual(meta["name"], "render-target")
                    if doc["kind"] == "RoleBinding" and meta.get("namespace") in {
                        target.controllers,
                        target.gitops,
                    }:
                        self.assertEqual(doc["subjects"][0]["namespace"], meta["namespace"])
                    if meta["name"] == "workflow-controller-configmap":
                        self.assertEqual(doc["data"]["instanceID"], consumer)
                        images.add(yaml.safe_load(doc["data"]["executor"])["image"])
                    if doc["kind"] in {"Deployment", "StatefulSet"}:
                        pod = doc["spec"]["template"]["spec"]
                        images.update(
                            c["image"] for c in pod["containers"] + pod.get("initContainers", [])
                        )
                self.assertEqual(images, set(selection().values()) if minimal else set(selection()))
