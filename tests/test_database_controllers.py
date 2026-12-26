"""Exercise the same controller gates in the checkout and installed wheel."""

import base64
import json
import tempfile
import unittest
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from src.k8s_infrastructure_provider import (
    cold_start,
    database,
    host_admission,
    image_staging,
    isolated,
    network,
    runtime,
)
from src.k8s_infrastructure_provider import minimal_database as provider
from src.k8s_infrastructure_provider.assets import GATEWAY_CRDS
from tests.fixtures import asset_http
from tests.fixtures.database_rollout import DatabaseCluster, reference
from tests.fixtures.minimal_network import CONFIG

ROOT = Path(__file__).resolve().parents[1]


def envelopes():
    return {
        r: {"cpuMillicores": 1750, "memoryBytes": m * 1024**2}
        for r, m in [("control-plane", 3484), ("worker", 7580)]
    }


class ControllerTests(unittest.TestCase):
    def test_controller_inventory_rejects_duplicate_deployments(self):
        manifest = {"kind": "Deployment", "metadata": {"name": "cert-manager"}}
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            provider.resources.controllers({"group": [manifest, manifest]})

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = isolated.Target("qual-db", "default", self.root, "minimal-demo", 18443)
        self.cluster = DatabaseCluster()
        self.network = Mock()
        self.bootstrap = self.network.bootstrap
        self.db = Mock(lifecycle=self.bootstrap.lifecycle)
        self.db.assets = database.Assets(ROOT)
        self.bootstrap.root = ROOT
        self.db.inventory.side_effect = self.cluster.inventory
        self.db.verify_driver.return_value = {"reviewed": True}
        self.network.list_resources.side_effect = self.cluster.list_resources
        self.controllers = provider.Controllers(self.cluster.kube, lambda *a: 30)
        self.budget = provider.resources.Budget(
            lambda target: envelopes(), lambda target: [], network.resources
        )
        self.checks = Mock()
        self.operation = provider.MinimalDatabase(
            self.db, self.network, self.controllers, self.budget, self.checks, lambda *a, **kw: []
        )

    def prepare(self, *, real_download=False):
        target = self.target
        target.directory.mkdir(mode=0o700)
        self.path = target.directory / f"{target.name}.database-qualification.json"
        identity = {"profile": "minimal-demo", "httpsPort": 18443}
        cold = dict(
            artifactDigest="revision",
            sourceProvenance={},
            toolVersions={},
            nodeImage="kind",
            networkAdmission={},
        )
        self.bootstrap.network_operation.return_value = nullcontext()
        self.bootstrap.network_bootstrap.return_value = cold, []
        self.bootstrap.source_digest.return_value = "revision"
        self.bootstrap.lifecycle.profiles.identity.return_value = identity
        self.bootstrap.lifecycle.runtime.incarnation.return_value = "initial"
        self.bootstrap.lifecycle.runtime.read_readiness.return_value = []
        previous = self.network_receipt()
        previous.update(
            cold,
            **identity,
            incarnation="initial",
            outcome="qualified",
            lastCompletedPhase="completion",
            installedNetworkQualified=True,
        )
        (target.directory / f"{target.name}.network-qualification.json").write_text(
            json.dumps(previous)
        )
        self.enterContext(
            patch.object(
                host_admission.compat.observation, "mem_available", return_value=6 * 1024**3
            )
        )
        self.enterContext(
            patch.object(host_admission.compat.observation, "host_id", return_value="boot")
        )
        self.enterContext(patch.object(image_staging.NodeImages, "disk_floor", return_value={}))
        self.enterContext(
            patch.object(cold_start.compat.checks, "tooling_metrics", return_value={})
        )
        self.prepare_assets(real_download=real_download)
        self.prepare_probes()

    def network_receipt(self):
        cni = self.network.network.assets
        cni.release_file.return_value = (
            ROOT / "clusters/local-kind/isolated-network-local/releases.json"
        )
        cni.selection.return_value = {"probes": {}}
        cni.labels.return_value = {network.compat.SELECTION_LABEL: "pins"}
        cni.download_bounded.return_value = b"chart", []
        docs = [
            {
                "kind": "Deployment" if n == "cilium-operator" else "DaemonSet",
                "metadata": {"name": n},
                "spec": {"replicas": 1},
            }
            for n in network.resources.CONTROLLERS
        ]
        bounds = {"pods": {}}
        cni.render_accounted.return_value = [], docs, bounds
        totals = {
            role: {"cpu": 0, "memory": 0} for role in ("control-plane", "worker", "unassigned")
        }
        self.network.foundation.return_value = dict(
            systemRequestsByRole=totals, systemLimitsByRole=totals
        )
        self.network.controller_pods.return_value = {"agent": {"uid": "agent"}}
        self.network.fixture_pods.return_value = {"echo": {"uid": "echo"}}
        return dict(
            networkSelection="pins",
            artifactPins=cni.selection.return_value,
            resourceEnvelope=bounds,
            foundation=self.network.foundation.return_value,
            controllerPods=self.network.controller_pods.return_value,
            fixturePods=self.network.fixture_pods.return_value,
            cachedImages={},
            nodeAllocatable=[],
            kernelEvidenceByStage={"pre-cilium": {}, "fixture-traffic": {}},
            nodePeakCeilingBytes={},
        )

    def prepare_assets(self, *, real_download=False):
        assets = yaml.safe_load((ROOT / "tests/fixtures/database-controllers.yaml").read_bytes())
        self.groups = self.db.assets.render(self.target, assets)
        for kind, name in [
            ("Service", "barman-cloud"),
            ("Issuer", "selfsigned-issuer"),
            ("Certificate", "barman-cloud-client"),
            ("Certificate", "barman-cloud-server"),
        ]:
            self.groups["barman"].append(
                dict(kind=kind, metadata=dict(name=name, namespace="cnpg-system"), spec={})
            )
        images = provider.resources.required_images(self.groups)
        self.network.staged_images.return_value = {
            self.target.name + "-worker": {
                image: {"configDigest": CONFIG} for image in images["worker"]
            }
        }
        if not real_download:
            self.enterContext(
                patch.object(database.Assets, "download_bounded", return_value={"kind-storage": []})
            )
        self.enterContext(patch.object(database.Assets, "render", return_value=self.groups))

    def prepare_remote_assets(self):
        self.asset_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bootstrap.commands.remaining_timeout.return_value = 30
        db_pins = self.db.assets.selection()
        net_pins = json.loads(
            (ROOT / "clusters/local-kind/isolated-network-local/releases.json").read_bytes()
        )
        asset_http.stage_database(self.asset_dir, db_pins)
        asset_http.stage_network(self.asset_dir, net_pins, GATEWAY_CRDS)
        db_file, net_file = self.asset_dir / "database.json", self.asset_dir / "network.json"
        db_file.write_text(json.dumps(db_pins))
        net_file.write_text(json.dumps(net_pins))
        self.db.assets = replace(self.db.assets, release_file=lambda: db_file)
        native_network = network.Assets(ROOT, lambda: net_file, lambda _: envelopes())
        self.network.network.assets.release_file.return_value = net_file
        self.network.network.assets.selection.side_effect = native_network.selection
        self.network.network.assets.download_bounded.side_effect = native_network.download_bounded
        previous = self.target.directory / f"{self.target.name}.network-qualification.json"
        previous.write_text(
            json.dumps(json.loads(previous.read_bytes()) | {"artifactPins": net_pins})
        )

    def record_recovery_resources(self):
        evidence = import_module(
            database.__name__.replace(
                "k8s_infrastructure_provider", "k8s_infrastructure_qualification"
            )
        )
        public_ca = "fixture API server CA\n"

        def kube(target, args, documents=None, **options):
            if args[:4] == ["-n", "cert-manager", "get", "configmap"]:
                return json.dumps({"data": {"ca.crt": public_ca}})
            if args[:2] == ["get", "validatingwebhookconfiguration"]:
                item = deepcopy(
                    self.cluster.objects["ValidatingWebhookConfiguration", args[2], None]
                )
                item["webhooks"][0]["clientConfig"]["caBundle"] = base64.b64encode(
                    public_ca.encode()
                ).decode()
                return json.dumps(item)
            self.cluster.kube(target, args, documents, **options)
            if args[0] == "create" and "-o" in args:
                assert documents is not None
                return json.dumps(self.cluster.objects[reference(documents[0])])
            return ""

        probes = evidence.ControllerProbes(
            kube,
            Mock(),
            Mock(),
            Mock(),
            Mock(),
            lambda _: nullcontext(),
            reference,
            Mock(),
            "fixture",
        )
        self.checks.recovery_certificate.side_effect = probes.recovery_certificate
        self.checks.create_recovery_certificate.side_effect = probes.create_recovery_certificate
        self.checks.probe_ca_injection.side_effect = probes.probe_ca_injection

    def prepare_probes(self):
        checks = self.checks
        checks.certificate_admission.return_value = {"accepted": True}
        checks.cnpg_admission.return_value = {"accepted": True}
        checks.certificate_evidence.return_value = {"cert": {"uid": "server"}}
        checks.issuer_evidence.return_value = {"uid": "issuer"}
        checks.probe_ca_injection.return_value = {"uid": "ca"}
        checks.barman_service_evidence.return_value = {"serviceUID": "service"}

    def qualify(self):
        return self.operation.qualify(self.target, {}, "boot")

    def refused(self, phase):
        with self.assertRaises(runtime.Failure) as failure:
            self.qualify()
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["failure"], failure.exception.evidence)
        self.assertEqual(saved["failure"]["phase"], phase)
        self.assertEqual(saved["outcome"], "failed")
        self.assertFalse(saved["installedDatabaseControllersQualified"])
        self.assertNotIn("private diagnostic", self.path.read_text())
        return saved

    def test_serial_replacements_preserve_every_controller_and_prove_recovery(self):
        self.prepare()
        result = self.qualify()
        self.assertEqual(result, json.loads(self.path.read_text()))
        self.assertTrue(result["installedDatabaseControllersQualified"])
        self.assertFalse(result["installedAcceptance"])
        order = [
            "cert-manager-webhook",
            "cert-manager-cainjector",
            "cert-manager",
            "cnpg-controller-manager",
            "barman-cloud",
        ]
        self.assertEqual(self.cluster.patches, [(name, n) for name in order for n in [0, 1]])
        for name in order:
            self.assertEqual(result["replacements"][name]["newPodUID"], name + "2")
        self.assertEqual(result["postRestartCAInjection"], {"uid": "ca"})

    def test_admission_cannot_substitute_a_different_pod(self):
        self.prepare()
        self.controllers.kube = Mock(return_value=json.dumps({"kind": "List", "items": []}))
        with self.assertRaisesRegex(ValueError, "unexpected resource"):
            self.controllers.admit_pod(
                self.target, provider.resources.controllers(self.groups)["cert-manager"]
            )

    def test_admission_cannot_change_worker_selection(self):
        self.prepare()
        manifest = provider.resources.controllers(self.groups)["cert-manager"]
        pod = {"spec": provider.compat.pod_spec(manifest) | {"nodeSelector": {}}}
        with self.assertRaisesRegex(ValueError, "finite placement"):
            provider.compat.check_pod(manifest, pod)

    def test_missing_deployment_after_create_stops_startup(self):
        self.prepare()
        self.db.inventory.side_effect = lambda target, documents: {}
        self.refused("startup-cert-manager-webhook")
        self.assertFalse(self.cluster.patches)

    def test_controller_on_another_node_stops_startup(self):
        self.prepare()

        def misplaced(target, kind):
            items = self.cluster.list_resources(target, kind)
            if kind == "pods":
                for pod in items:
                    pod["spec"]["nodeName"] = "other-worker"
            return items

        self.network.list_resources.side_effect = misplaced
        self.refused("startup-cert-manager-webhook")
        self.assertFalse(self.cluster.patches)

    def test_lost_support_resource_blocks_completion(self):
        self.prepare()

        def inventory(target, documents):
            found = self.cluster.inventory(target, documents)
            if any(item["kind"] == "StorageClass" for item in documents) and found:
                found.popitem()
            return found

        self.db.inventory.side_effect = inventory
        self.refused("completion")

    def test_failed_resume_preserves_drain_and_blocks_retry(self):
        self.prepare()
        self.cluster.fail_resume = True
        saved = self.refused("restart-cert-manager-webhook")
        self.assertEqual(saved["lastCompletedPhase"], "drained-cert-manager-webhook")
        self.assertNotIn("cert-manager-webhook", saved["controllerPods"])
        with self.assertRaisesRegex(runtime.Failure, "network-continuation"):
            self.qualify()
        self.assertEqual(json.loads(self.path.read_text()), saved)

    def test_changed_deployment_after_drain_never_scales_up(self):
        self.prepare()
        self.cluster.change_uid = True
        self.refused("restart-cert-manager-webhook")
        self.assertEqual(self.cluster.patches, [("cert-manager-webhook", 0)])

    def test_old_pod_is_not_recovery(self):
        self.prepare()
        self.cluster.keep_pod_uid = True
        self.assertEqual(
            self.refused("restart-cert-manager-webhook")["lastCompletedPhase"],
            "drained-cert-manager-webhook",
        )

    def test_substituted_issuer_stops_remaining_restarts(self):
        self.prepare()
        self.checks.issuer_evidence.side_effect = [{"uid": "issuer"}, {"uid": "changed"}]
        self.assertEqual(
            self.refused("recovery-cert-manager-webhook")["lastCompletedPhase"],
            "restart-cert-manager-webhook",
        )
        self.assertEqual(len(self.cluster.patches), 2)

    def test_changed_plugin_service_never_reports_completion(self):
        self.prepare()
        self.checks.barman_service_evidence.side_effect = [
            {"serviceUID": "old"},
            {"serviceUID": "other"},
        ]
        self.refused("recovery-barman-cloud")

    def test_changed_source_before_download(self):
        self.prepare()
        self.bootstrap.source_digest.return_value = "other"
        self.refused("release-assets")
        self.assertFalse(self.cluster.objects)

    def test_changed_network_release_before_download(self):
        self.prepare()
        self.network.network.assets.selection.return_value = {"probes": {}, "drift": True}
        self.refused("release-assets")
        self.assertFalse(self.cluster.objects)

    def test_unexpected_issuer_precedes_cluster_writes(self):
        self.prepare()
        self.groups["barman"].append(
            {"kind": "Issuer", "metadata": {"name": "other", "namespace": "cnpg-system"}}
        )
        self.refused("release-assets")
        self.assertFalse(self.cluster.objects)

    def test_missing_controller_precedes_cluster_writes(self):
        self.prepare()
        self.groups["cnpg"] = [i for i in self.groups["cnpg"] if i["kind"] != "Deployment"]
        self.refused("release-assets")
        self.assertFalse(self.cluster.objects)

    def test_changed_network_envelope_precedes_cluster_writes(self):
        self.prepare()
        self.network.network.assets.render_accounted.return_value[-1]["changed"] = True
        self.refused("release-assets")
        self.assertFalse(self.cluster.objects)

    def test_changed_network_pod_blocks_database_admission(self):
        self.prepare()
        self.network.controller_pods.return_value = {}
        self.refused("controller-admission")
        self.assertFalse(self.cluster.objects)

    def test_preexisting_resources_prevent_adoption(self):
        self.prepare()
        self.db.inventory.side_effect = None
        self.db.inventory.return_value = {"foreign": {}}
        self.refused("controller-admission")
        self.assertFalse(self.cluster.objects)

    def test_changed_source_after_rollout(self):
        self.prepare()
        self.bootstrap.source_digest.side_effect = ["revision", "changed"]
        self.refused("completion")

    def test_binding_refuses_a_competing_checkout(self):
        from dataclasses import replace

        with self.assertRaisesRegex(ValueError, "same provider source"):
            replace(self.operation, network=Mock())

    def test_missing_listener_precedes_state_access(self):
        from dataclasses import replace

        with self.assertRaisesRegex(ValueError, "HTTPS listener"):
            self.operation.qualify(replace(self.target, https_port=None), {}, "boot")
        self.bootstrap.network_operation.assert_not_called()

    def command(self, *, execute=True, bound=False):
        import io
        from contextlib import redirect_stdout

        from scripts import database as cli
        from scripts.providers.local_kind.minimal_demo.database import qualification as legacy

        request = self.root / "request.json"
        if execute:
            request.write_text("{}")
        if not bound and type(legacy.operations) is provider.MinimalDatabase:
            self.enterContext(patch.multiple(legacy.operations, **vars(self.operation)))
            main = cli.main
        else:
            main = database.Command(
                database.Policy(self.db),
                Mock(),
                Mock(),
                self.operation.qualify,
                Mock(),
                Mock(),
                Mock(),
            ).main
        with redirect_stdout(io.StringIO()) as output:
            code = main(
                [
                    "qualify",
                    "--profile",
                    "minimal-demo",
                    "--consumer",
                    "qual-db",
                    "--docker-context",
                    "default",
                    "--state-root",
                    str(self.root),
                    "--https-port",
                    "18443",
                    *(
                        ["--host-id", "boot", "--request", str(request), "--execute"]
                        if execute
                        else []
                    ),
                ]
            )
        return code, json.loads(output.getvalue())

    def test_cli_retains_sanitized_restart_failure(self):
        self.prepare()
        self.cluster.fail_resume = True
        code, result = self.command()
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"], json.loads(self.path.read_text())["failure"])
        self.assertIn("private database qualification receipt", result["receipt"])
        self.assertNotIn("private diagnostic", str(result))

    def test_cli_matches_qualified_receipt(self):
        self.prepare()
        code, result = self.command()
        self.assertEqual(code, 0)
        self.assertEqual(result, json.loads(self.path.read_text()))
        self.assertFalse(result["installedAcceptance"])

    def test_cli_preview_discloses_downloads_and_recovery_creates(self):
        self.prepare(real_download=True)
        self.prepare_remote_assets()
        self.record_recovery_resources()
        with asset_http.environment(self.asset_dir, mode="count"):
            code, preview = self.command(execute=False, bound=True)
            self.assertEqual(code, 0)
            self.assertFalse(self.path.exists())
            self.assertFalse(self.cluster.objects)
            self.assertFalse(list(self.asset_dir.glob("transfer-*")))
            self.bootstrap.network_operation.assert_not_called()
            code, result = self.command(bound=True)
        self.assertEqual(code, 0, result)
        self.assertEqual(len(list(self.asset_dir.glob("transfer-*"))), 27)
        self.assertTrue(result["installedDatabaseControllersQualified"])
        recovery = [
            item
            for (kind, name, _), item in self.cluster.objects.items()
            if kind == "Certificate" and name not in {"barman-cloud-client", "barman-cloud-server"}
        ]
        self.assertEqual(len(recovery), 1)
        self.assertEqual(recovery[0]["metadata"]["namespace"], "cnpg-system")
        webhook = self.cluster.objects[
            "ValidatingWebhookConfiguration", result["postRestartCAInjection"]["name"], None
        ]
        self.assertEqual(webhook["webhooks"][0]["rules"], [])
        self.assertEqual(webhook["webhooks"][0]["failurePolicy"], "Ignore")
        for field in ("mutations", "qualification"):
            self.assertIn(
                "three pinned database manifests and 24 networking assets", preview[field]
            )
            self.assertIn("pre-staged images", preview[field])
            self.assertIn("recovery Certificate", preview[field])
            self.assertIn("inert cluster-scoped ValidatingWebhookConfiguration", preview[field])
