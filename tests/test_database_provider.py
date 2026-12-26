"""Replay database operations with staged releases and a recording Kubernetes adapter."""

import copy
import io
import json
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from src.k8s_infrastructure_provider import database as provider
from src.k8s_infrastructure_provider.isolated import Target
from src.k8s_infrastructure_qualification import database as evidence

ROOT = Path(__file__).resolve().parents[1]


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.target = Target("neutral", "local-engine", ROOT, "isolated-network-local", 18444)
        self.assets = provider.Assets(ROOT)
        self.kube = Mock()
        self.lifecycle = Mock()
        self.db = provider.Database(self.assets, self.lifecycle, self.kube, Mock(), Mock(), Mock())

    def invoke(self, action, *options):
        cli = provider.Command(
            provider.Policy(self.db), Mock(), Mock(), Mock(), Mock(), Mock(), Mock()
        )
        return json.loads(self.run_cli(cli, action, *options))

    def run_cli(self, cli, action, *options, status=0):
        args = [
            action,
            "--profile",
            self.target.profile,
            "--consumer",
            self.target.consumer,
            "--docker-context",
            self.target.docker_context,
            "--state-root",
            str(self.target.state_root),
            "--https-port",
            str(self.target.https_port),
            *options,
        ]
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(args), status, output.getvalue())
        return output.getvalue()

    def test_qualification_preview_matches_neutral_admission_writes(self):
        self.target = replace(
            self.target, state_root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        )
        policy = provider.Policy(self.db)
        probes = evidence.Probes(self.kube, Mock(), Mock(), Mock(), "local-retained")
        qualification = evidence.Qualification(
            probes, Mock(return_value={}), policy.configure, Mock(), Mock()
        )
        cli = provider.Command(
            policy, Mock(), qualification.qualify, Mock(), Mock(), Mock(), Mock()
        )
        preview = json.loads(self.run_cli(cli, "qualify"))
        self.kube.assert_not_called()
        self.assertFalse(self.target.directory.exists())
        namespace = json.dumps(
            {"metadata": {"labels": {"k8s-infrastructure.io/consumer": "neutral"}}}
        )
        desired = policy.objects(self.target, ("neutral-database-qual",))
        for item in desired:
            item["metadata"]["generation"] = 1
            item["status"] = {"observedGeneration": 1}
        self.kube.side_effect = [
            "",
            "",
            namespace,
            "",
            "",
            namespace,
            json.dumps({"items": desired}),
            ValueError("fixture admission stop"),
        ]
        result = self.run_cli(cli, "qualify", "--execute", status=1)
        self.assertIn("fixture admission stop", result)
        (writes,) = [
            call.args[2] for call in self.kube.call_args_list if call.args[1][0] == "apply"
        ]
        self.assertEqual(
            Counter(item["kind"] for item in writes),
            {
                "ResourceQuota": 1,
                "ValidatingAdmissionPolicy": 2,
                "ValidatingAdmissionPolicyBinding": 2,
            },
        )
        self.assertEqual(writes[0]["metadata"]["namespace"], "neutral-database-qual")
        self.assertTrue(all("namespace" not in item["metadata"] for item in writes[1:]))
        for field in ("mutations", "qualification"):
            self.assertIn("neutral-database-qual", preview[field])
            self.assertIn("ResourceQuota", preview[field])
            self.assertIn("cluster-scoped", preview[field])
            self.assertIn("ValidatingAdmissionPolicy ", preview[field])
            self.assertIn("ValidatingAdmissionPolicyBinding", preview[field])

    def test_retained_class_cannot_be_default_or_delete(self):
        expected = self.assets.storage_class(self.target)
        self.assertEqual(expected["metadata"]["name"], "local-retained")
        self.assertEqual(expected["reclaimPolicy"], "Retain")
        self.assertEqual(expected["volumeBindingMode"], "WaitForFirstConsumer")
        for actual in [
            expected | {"reclaimPolicy": "Delete"},
            expected
            | {
                "metadata": expected["metadata"]
                | {"annotations": {"storageclass.kubernetes.io/is-default-class": "true"}}
            },
        ]:
            self.kube.return_value = json.dumps(actual)
            with self.assertRaises(ValueError):
                self.db.observe(self.target, [expected], {}, source={})

    def test_namespace_ownership_and_native_admission(self):
        policy = provider.Policy(self.db)
        names = ("neutral-db",)
        self.kube.return_value = json.dumps({"metadata": {"labels": {}}})
        with self.assertRaisesRegex(ValueError, "foreign"):
            policy.configure(self.target, names)
        self.assertEqual(self.kube.call_count, 1)
        ns = json.dumps({"metadata": {"labels": {"k8s-infrastructure.io/consumer": "neutral"}}})
        desired = policy.objects(self.target, names)
        for doc in desired:
            doc["metadata"]["generation"] = 2
            doc["status"] = {"observedGeneration": 2}
        current = json.dumps({"items": desired})
        stale = current.replace('"observedGeneration": 2', '"observedGeneration": 1')
        self.kube.side_effect = [ns, "", "", ns, stale, ns, current]
        with patch("time.sleep") as wait:
            result = policy.configure(self.target, names)
        wait.assert_called_once_with(2)
        self.assertFalse(result["physicalQuotaEnforced"])
        self.assertEqual(result["maximumClaims"], 4)
        self.kube.side_effect = [ns, "", "", ns, stale]
        with (
            patch("time.monotonic", side_effect=[0, 61]),
            self.assertRaisesRegex(ValueError, "incomplete"),
        ):
            policy.configure(self.target, names)
        for index, key in [(0, "scopes"), (2, "matchResources")]:
            with (
                patch.dict(desired[index]["spec"], {key: ["extra"]}),
                self.assertRaises(ValueError),
            ):
                self.kube.side_effect = [ns, json.dumps({"items": desired})]
                policy.health(self.target, names)
        self.kube.side_effect = [ns, ""]
        with self.assertRaisesRegex(ValueError, "missing"):
            policy.health(self.target, names)

    def test_checkout_release_and_image_selection(self):
        directory = ROOT / "clusters/local-kind"
        args = [
            (directory / name).read_text()
            for name in [
                "kind-perfeng-checkout/database.json",
                "isolated-network-local/database/releases.json",
                "isolated-network-local/releases.json",
            ]
        ] + ["checkout"]
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(provider.compat.preview(args), 0)
        data = json.loads(output.getvalue())
        self.assertEqual(data["placement"]["cnpg"], "checkout-worker2")
        self.assertFalse(data["storage"]["defaultClass"])
        for i in [0, 1, 2]:
            changed = args.copy()
            changed[i] = changed[i].replace("sha256:", "invalid:")
            self.assertEqual(provider.compat.preview(changed), 1)
        for section in ["assets", "images"]:
            release = self.assets.selection()
            release[section].pop("cnpg")
            with self.assertRaisesRegex(ValueError, "inventory"):
                self.assets.selection(json.dumps(release).encode())

    def staged(self):
        original = yaml.safe_load((ROOT / "tests/fixtures/database-controllers.yaml").read_bytes())
        groups = self.assets.render(self.target, original)
        storage = self.assets.storage_class(self.target)
        groups["barman"].append(
            {
                "kind": "Certificate",
                "metadata": {
                    "name": "tls",
                    "namespace": "cnpg-system",
                    "labels": self.assets.labels(self.target),
                },
            }
        )
        docs = [d for group in groups.values() for d in group] + [storage]
        driver: list[dict] = [
            {
                "kind": "StorageClass",
                "metadata": {"name": "standard"},
                "provisioner": "local",
                "reclaimPolicy": "Delete",
                "volumeBindingMode": "WaitForFirstConsumer",
            },
            {
                "kind": "Deployment",
                "metadata": {"name": "local-path-provisioner"},
                "spec": {"template": {"spec": {"containers": [{}]}}},
            },
            {
                "kind": "ConfigMap",
                "metadata": {"name": "local-path-config", "uid": "original"},
                "data": {"test": "config"},
            },
        ]
        self.lifecycle.runtime.command.return_value = "Available\n8589934592"
        self.lifecycle.source_identity.return_value = {"providerRevision": "sample"}
        live: dict[tuple, dict] = {}

        def kubectl(target, args, items=None, **kwargs):
            if "-f" in args:
                assert items is not None
                if args[0] == "apply":
                    self.assertIn("--server-side", args)
                    self.assertNotIn("--force-conflicts", args)
                    for item in items:
                        live[item["kind"], item["metadata"]["name"]] = item
                    return ""
                return json.dumps(
                    {
                        "items": [
                            live[d["kind"], d["metadata"]["name"]]
                            for d in items
                            if (d["kind"], d["metadata"]["name"]) in live
                        ]
                    }
                )
            if "get" in args:
                return json.dumps(next(d for d in driver if d["kind"] in args))
            return ""

        self.kube.side_effect = kubectl
        return original, groups, docs, driver, live

    def test_controller_inventory_and_install_order(self):
        self.target = replace(
            self.target, state_root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        )
        original, _, _, driver, live = self.staged()
        self.lifecycle.runtime.incarnation.return_value = "fixture"
        with patch.object(
            provider.Assets, "download", return_value=original | {"kind-storage": driver}
        ):
            preview = self.invoke("apply")
            self.assertIn("local-retained StorageClass", preview["mutations"])
            self.assertFalse(live)
            self.kube.assert_not_called()
            installed = self.invoke("apply", "--execute")
            self.assertEqual(installed["dataRetention"], "requires separate native qualification")
            self.assertIn("consumer drill", installed["backupIntegration"]["backupRestore"])
            order = [key[1] for key in live if key[0] == "Deployment"]
            self.assertEqual(len(order), 5)
            self.assertEqual(order[-2:], ["cnpg-controller-manager", "barman-cloud"])
            self.assertEqual(list(live)[-1], ("StorageClass", "local-retained"))
            self.assertTrue(all(name.startswith("cert-manager") for name in order[:3]))
            self.kube.reset_mock()
            preview = self.invoke("health")
            self.assertIn("no desired-state mutation", preview["mutations"])
            self.kube.assert_not_called()
            self.assertEqual(self.invoke("health", "--execute")["controllerReadiness"], "observed")
            self.assertFalse(any(c.args[1][0] == "apply" for c in self.kube.call_args_list))
            operator = live["Deployment", "cnpg-controller-manager"]
            with self.assertRaisesRegex(ValueError, "missing"):
                self.db.operator(self.target)
            operator["metadata"]["uid"] = "observed"
            self.assertEqual(self.db.operator(self.target)[1]["metadata"]["uid"], "observed")

    def test_existing_delete_class_stops_before_controller_writes(self):
        _, groups, docs, _, live = self.staged()
        live["StorageClass", "local-retained"] = docs[-1] | {"reclaimPolicy": "Delete"}
        with self.assertRaisesRegex(ValueError, "reclaimPolicy drift"):
            self.db.install_rendered(self.target, groups, docs, {})
        self.assertEqual(list(live), [("StorageClass", "local-retained")])

    def test_occupied_or_incomplete_inventory_is_refused(self):
        _, groups, docs, _, live = self.staged()
        storage = docs[-1]
        live.update({(d["kind"], d["metadata"]["name"]): d for d in docs})
        with self.assertRaisesRegex(ValueError, "vacant"):
            self.db.install_rendered(self.target, groups, docs, {}, record_created=Mock())
        live.pop(("Deployment", "barman-cloud"))
        with self.assertRaisesRegex(ValueError, "missing"):
            self.db.observe(self.target, docs, {})
        with patch.dict(groups, {"cnpg": []}), self.assertRaisesRegex(ValueError, "controller"):
            self.db.install_rendered(self.target, groups, docs, {})
        with self.assertRaisesRegex(ValueError, "inventory"):
            self.db.install_rendered(self.target, groups, list(reversed(docs)), {})
        with (
            patch.dict(storage, {"reclaimPolicy": "Delete"}),
            self.assertRaisesRegex(ValueError, "storage class"),
        ):
            self.db.install_rendered(self.target, groups, docs, {})

    def test_fresh_creation_records_each_identity_and_rerun_reuses_schemas(self):
        _, groups, docs, _, live = self.staged()
        created = []

        def create(target, item, *, manager):
            self.assertEqual(manager, "k8s-infrastructure-database")
            live[item["kind"], item["metadata"]["name"]] = item
            return item | {"metadata": item["metadata"] | {"uid": "recorded"}}

        db = provider.Database(
            self.assets, self.lifecycle, self.kube, create, Mock(), lambda data: data
        )
        db.install_rendered(self.target, groups, docs, {}, source={}, record_created=created.append)
        self.assertEqual(len(created), len(docs))
        self.assertTrue(all(d["metadata"]["uid"] == "recorded" for d in created))
        db.install_rendered(self.target, groups, docs, {}, source={})

    def test_driver_capacity_and_inherited_configuration(self):
        _, _, _, driver, _ = self.staged()
        db = provider.Database(
            self.assets, self.lifecycle, self.kube, Mock(), Mock(), lambda data: data
        )
        self.assertEqual(
            db.verify_driver(
                replace(self.target, profile="minimal-demo"),
                driver,
                worker="sut",
                docker_host="unix:///fixture",
            )["configurationUID"],
            "original",
        )
        self.lifecycle.runtime.command.return_value = "0"
        with self.assertRaisesRegex(ValueError, "less than"):
            db.verify_driver(self.target, driver)
        for item, field in zip(driver, ["reclaimPolicy", "spec", "data"], strict=True):
            changed = copy.deepcopy(driver)
            if field == "spec":
                changed[1]["spec"]["replicas"] = 9
            else:
                changed[driver.index(item)][field] = "different"
            with self.assertRaisesRegex(ValueError, "differs"):
                db.verify_driver(self.target, changed)

    def test_extra_authority_and_schema_drift(self):
        _, _, _, _, live = self.staged()
        labels = self.assets.labels(self.target)
        for kind, change in [
            ("ConfigMap", {"data": {"extra": "1"}}),
            ("ClusterRole", {"aggregationRule": {"extra": "1"}}),
            ("CustomResourceDefinition", {"spec": {"scope": "other"}}),
        ]:
            desired = {"kind": kind, "metadata": {"name": "sample", "labels": labels}}
            live[kind, "sample"] = desired | change
            with self.assertRaises(ValueError):
                self.db.observe(self.target, [desired], {})

    def test_command_routes_and_private_failure_messages(self):
        database = Mock(assets=self.assets)
        policy = Mock(database=database)
        spaces = Mock(return_value=("neutral-db",))
        qualify = Mock(return_value={})
        minimal = Mock(return_value={})
        verify = Mock()
        cli = provider.Command(
            policy,
            spaces,
            qualify,
            minimal,
            lambda _: {"worker": ["fixture"]},
            verify,
            lambda *_: {},
        )
        database.health.return_value = {}
        database.install.return_value = {}
        policy.health.return_value = {}
        policy.configure.return_value = {}
        args = [
            "--consumer",
            "qual-test",
            "--state-root",
            self.enterContext(tempfile.TemporaryDirectory()),
            "--docker-context",
            "local-engine",
            "--https-port",
            "18444",
            "--execute",
            "--profile",
        ]
        regular = [*args, self.target.profile]
        small = [*args, "minimal-demo"]
        delegated = [*regular, "--delegation", "fixture"]
        with redirect_stdout(io.StringIO()) as out, tempfile.TemporaryDirectory() as tmp:
            with patch.object(
                provider.Assets,
                "download",
                return_value=yaml.safe_load(
                    (ROOT / "tests/fixtures/database-controllers.yaml").read_bytes()
                ),
            ):
                self.assertEqual(cli.main(["asset-check"]), 0, out.getvalue())
                verify.assert_called_once_with("database", {"worker": ["fixture"]})
            for action, operation in [
                ("apply", policy.configure),
                ("handoff", policy.health),
                ("health", database.health),
            ]:
                self.assertEqual(cli.main([action, *delegated]), 0)
                operation.assert_called()
            self.assertEqual(cli.main(["qualify", *delegated]), 1)
            qualify.assert_not_called()
            self.assertEqual(cli.main(["qualify", *regular]), 0)
            qualify.assert_called_once()
            spaces.return_value = ()
            for argv in [
                ["health"],
                ["apply", *delegated],
                ["health", *small],
                ["qualify", *small],
                ["apply", *regular, "--host-id", "h"],
            ]:
                self.assertEqual(cli.main(argv), 1)
            path = Path(tmp) / "input"
            argv = ["qualify", *small, "--request", str(path), "--host-id", "host"]
            path.write_text("private-input")
            self.assertEqual(cli.main(argv), 1)
            path.write_text("{}")
            self.assertEqual(cli.main(argv), 0)
            minimal.assert_called_once()
            database.health.side_effect = OSError("private-input")
            self.assertEqual(cli.main(["health", *regular]), 1)
            self.assertNotIn("private-input", out.getvalue())
