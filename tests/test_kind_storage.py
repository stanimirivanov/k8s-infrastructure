"""Verify the offline kind reference against the pre-migration storage inventory."""

import hashlib
import json
import unittest
from unittest.mock import patch

import yaml

from scripts.capabilities.database.assets import selection
from scripts.providers.local_kind.minimal_demo import foundation
from src.k8s_infrastructure_provider.assets import database_assets


class KindStorageTests(unittest.TestCase):
    def setUp(self):
        release = selection()
        self.pin = release["assets"]["kind-storage"]
        self.images = release["images"]

    def storage(self):
        with patch("subprocess.run", side_effect=AssertionError("unexpected transfer")):
            return database_assets({"kind-storage": self.pin}, self.images, quiet=True)[
                "kind-storage"
            ]

    def test_normalized_documents_match_the_reviewed_kind_release(self):
        documents = self.storage()
        self.assertEqual(len(documents), 9)
        (config,) = (doc["data"] for doc in documents if doc["kind"] == "ConfigMap")
        config["helperPod.yaml"] = yaml.safe_load(config["helperPod.yaml"])
        # Computed from the old parser at 809effa using the verified v0.31.0 source.
        self.assertEqual(
            hashlib.sha256(json.dumps(documents, sort_keys=True).encode()).hexdigest(),
            "0254dad60cfc18828f6c274c0859cf211cf29d8fd1fd1fcceeaae48706cd0052",
        )

    def test_refuses_a_different_release_or_image_before_any_transfer(self):
        for pins, key, changed in (
            (self.pin, "version", "0.32.0"),
            (self.pin, "url", "https://example.invalid/manifest"),
            (self.pin, "sha256", "0" * 64),
            (self.images, "kind-helper", self.images["kind-provisioner"]),
            (self.images, "kind-provisioner", self.images["kind-helper"]),
        ):
            with self.subTest(key=key), patch.dict(pins, {key: changed}):
                with self.assertRaisesRegex(ValueError, "[Kk]ind storage"):
                    self.storage()

    def test_foundation_bounds_the_reviewed_provisioner_and_helper_only(self):
        documents = self.storage()
        rendered = {}

        def invoke(command):
            if command[2] == "cat":
                return yaml.safe_dump_all(documents)
            if command[2] == "sh":
                rendered[command[-2]] = command[-1]
            return ""

        foundation.prepare_control_plane("fixture", invoke)
        bounded = list(yaml.safe_load_all(rendered[foundation.STORAGE_MANIFEST]))
        unchanged = [d for d in documents if d["kind"] not in {"Deployment", "ConfigMap"}]
        self.assertEqual(
            [d for d in bounded if d["kind"] not in {"Deployment", "ConfigMap"}], unchanged
        )
        (deployment,) = (doc for doc in bounded if doc["kind"] == "Deployment")
        (config,) = (doc["data"] for doc in bounded if doc["kind"] == "ConfigMap")
        (driver,) = deployment["spec"]["template"]["spec"]["containers"]
        (helper,) = yaml.safe_load(config["helperPod.yaml"])["spec"]["containers"]
        self.assertEqual(driver["resources"]["limits"], {"cpu": "200m", "memory": "64Mi"})
        self.assertEqual(helper["resources"]["limits"], {"cpu": "100m", "memory": "64Mi"})
        self.assertEqual(helper["image"], self.images["kind-helper"])
        self.assertEqual(helper["imagePullPolicy"], "Never")
