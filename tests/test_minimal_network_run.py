"""Replay minimal-demo qualification in the installed and selected packages."""

import json
import tempfile
import unittest
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

from src.k8s_infrastructure_provider import (
    cold_start,
    host_admission,
    image_staging,
    isolated,
    minimal_network,
    network,
    runtime,
)
from src.k8s_infrastructure_provider.assets import GATEWAY_CRDS
from src.k8s_infrastructure_qualification import network as probes
from tests.fixtures import asset_http
from tests.fixtures import network_chart as render
from tests.fixtures.minimal_network import CONFIG, Cluster, inspect_image


class MinimalRunTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = isolated.Target("qual-net", "local", self.root, "minimal-demo", 18443)
        self.bootstrap = Mock(root=render.ROOT)
        self.cni = Mock(lifecycle=self.bootstrap.lifecycle)
        self.cni.assets.root = self.bootstrap.root
        self.checks = Mock()
        self.provider = minimal_network.MinimalNetwork(self.cni, self.bootstrap)
        self.operation = probes.MinimalQualification(self.provider, self.checks)

    def test_profile_listener_consumer_and_hostname_precede_private_state(self):
        for consumer, profile, port, hostname in (
            ("qual-net", "isolated-network-local", 18443, "qual-net.localhost"),
            ("qual-net", "minimal-demo", None, "qual-net.localhost"),
            ("active", "minimal-demo", 18443, "active.localhost"),
            ("qual-net", "minimal-demo", 18443, "https://private"),
        ):
            target = isolated.Target(consumer, "local", self.root, profile, port)
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.operation.qualify(target, hostname, {}, "boot")
        self.bootstrap.network_operation.assert_not_called()

    def prepare(self, *, real_download=False):
        self.target.directory.mkdir(mode=0o700)
        self.path = self.target.directory / f"{self.target.name}.network-qualification.json"
        self.cluster = Cluster(self.target, cold_start.compat.foundation)
        self.cni.kube.side_effect = self.cluster.kube
        self.cni.inventory.side_effect = self.cluster.inventory
        self.cni.apply_objects.side_effect = self.cluster.apply
        self.checks.workloads = probes.fixtures.workloads
        self.checks.create_fixtures.side_effect = self.cluster.create
        self.checks.traffic.return_value = {"denied": True}
        self.checks.tls.return_value = {"routed": True}
        self.prepare_bootstrap()
        data = render.chart()
        self.bounds = {
            "control-plane": {"cpuMillicores": 1750, "memoryBytes": 3484 * 1024**2},
            "worker": {"cpuMillicores": 1750, "memoryBytes": 7580 * 1024**2},
        }
        if real_download:
            self.asset_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
            pins = json.loads(render.RELEASE.read_bytes())
            asset_http.stage_network(self.asset_dir, pins, GATEWAY_CRDS)
            release = self.asset_dir / "releases.json"
            release.write_text(json.dumps(pins))
            self.cni.assets = network.Assets(
                render.ROOT, lambda: release, lambda target: self.bounds
            )
        else:
            self.cni.assets = network.Assets(
                render.ROOT, lambda: render.RELEASE, lambda target: self.bounds
            )
            self.enterContext(
                patch.object(network.Assets, "selection", return_value=render.staged(data))
            )
            self.enterContext(
                patch.object(network.Assets, "download_bounded", return_value=(data, []))
            )

    def prepare_bootstrap(self):
        prior = dict(
            artifactDigest="revision",
            sourceProvenance={},
            nodeImage="kind",
            toolVersions={},
            networkAdmission={},
        )
        nodes = {
            "control-plane": dict(memoryBytes=4 * 1024**3),
            "worker": dict(memoryBytes=8 * 1024**3),
        }
        journals = [dict(role=r, id=r, name=self.target.name + "-" + r) for r in nodes]
        bootstrap = self.bootstrap
        bootstrap.network_operation.return_value = nullcontext()
        bootstrap.network_bootstrap.return_value = prior, journals
        bootstrap.lifecycle.profiles.identity.return_value = dict(
            profile=self.target.profile, httpsPort=18443
        )
        bootstrap.lifecycle.profiles.load_profile.return_value = dict(nodes=nodes)
        bootstrap.lifecycle.runtime.incarnation.return_value = "initial"
        bootstrap.lifecycle.runtime.read_readiness.return_value = []
        bootstrap.commands.remaining_timeout.return_value = 30
        bootstrap.commands.command.side_effect = inspect_image
        bootstrap.source_digest.return_value = "revision"
        bootstrap.node_metrics.return_value = {
            j["name"]: dict(id=j["id"], startedAt=1, cgroupIdentity="original", memoryPeakBytes=1)
            for j in journals
        }
        obs = host_admission.compat.observation
        self.memory = self.enterContext(
            patch.object(obs, "mem_available", return_value=6 * 1024**3)
        )
        self.enterContext(patch.object(obs, "host_id", return_value="boot"))
        self.enterContext(patch.object(image_staging.NodeImages, "disk_floor", return_value={}))
        self.enterContext(
            patch.object(cold_start.compat.checks, "tooling_metrics", return_value={})
        )

    def qualify(self):
        return self.operation.qualify(self.target, "qual-net.localhost", {}, "boot")

    def refused(self, phase):
        with self.assertRaises(runtime.Failure) as failure:
            self.qualify()
        receipt = json.loads(self.path.read_text())
        self.assertEqual(receipt["failure"], failure.exception.evidence)
        self.assertEqual(receipt["failure"]["phase"], phase)
        self.assertEqual(receipt["outcome"], "failed")
        self.assertFalse(receipt["installedNetworkQualified"])
        self.assertFalse(receipt["installedAcceptance"])
        self.assertNotIn("sensitive", self.path.read_text())
        return receipt

    def test_exact_images_ordered_startup_and_distinct_probe_evidence(self):
        self.prepare()
        result = self.qualify()
        self.assertEqual(result["outcome"], "qualified")
        self.assertTrue(result["installedNetworkQualified"])
        self.assertFalse(result["installedAcceptance"])
        self.assertEqual(result["networkEvidence"], {"denied": True})
        self.assertEqual(result["tlsEvidence"], {"routed": True})
        self.assertEqual(
            self.cluster.changes[-4:],
            [
                ("DaemonSet", "cilium"),
                ("DaemonSet", "cilium-envoy"),
                ("Deployment", "cilium-operator"),
                ("GatewayClass", "cilium"),
            ],
        )
        self.assertEqual(len(result["controllerPods"]), 5)
        self.assertEqual(len(result["cachedImages"]), 2)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.path.read_text()), result)

    def test_changed_cri_repository_stops_before_api_writes(self):
        self.prepare()
        self.bootstrap.commands.command.side_effect = None
        self.bootstrap.commands.command.return_value = json.dumps(
            dict(status=dict(id=CONFIG, repoDigests=["foreign"]))
        )
        self.refused("image-admission")
        self.cni.install_apis.assert_not_called()
        self.assertFalse(self.cluster.changes)

    def test_absent_controller_stops_before_envoy(self):
        self.prepare()
        self.cni.inventory.side_effect = None
        self.cni.inventory.return_value = {}
        self.refused("startup-cilium")
        self.assertEqual(self.cluster.changes[-1], ("DaemonSet", "cilium"))
        self.checks.create_fixtures.assert_not_called()

    def test_interrupt_retains_last_verified_stage_and_blocks_retry(self):
        self.prepare()
        self.cni.wait_controller.side_effect = [None, KeyboardInterrupt()]
        receipt = self.refused("startup-cilium-envoy")
        self.assertEqual(receipt["lastCompletedPhase"], "startup-cilium")
        self.assertEqual(receipt["failure"]["category"], "cancelled")
        with self.assertRaises(FileExistsError):
            self.qualify()
        self.assertEqual(receipt, json.loads(self.path.read_text()))
        self.checks.traffic.assert_not_called()

    def test_oversized_render_stops_before_staged_images(self):
        self.prepare()
        self.bounds["control-plane"]["memoryBytes"] = 1
        self.refused("network-assets")
        self.bootstrap.commands.command.assert_not_called()
        self.cni.install_apis.assert_not_called()

    def test_traffic_failure_after_readiness_cannot_qualify(self):
        self.prepare()
        self.checks.traffic.side_effect = ValueError("sensitive probe response")
        receipt = self.refused("allowed-denied-traffic")
        self.cni.observe.assert_called_once()
        self.checks.tls.assert_not_called()
        self.assertNotIn("networkEvidence", receipt)

    def test_bad_certificate_keeps_only_completed_traffic(self):
        self.prepare()
        self.checks.tls.side_effect = ValueError("sensitive certificate")
        receipt = self.refused("gateway-and-policy")
        self.assertEqual(receipt["lastCompletedPhase"], "allowed-denied-traffic")
        self.assertNotIn("tlsEvidence", receipt)

    def test_replacement_during_tls_invalidates_successful_probes(self):
        self.prepare()

        def replace(target, hostname):
            self.cluster.pods[-1]["metadata"]["uid"] = "other"
            return {"routed": True}

        self.checks.tls.side_effect = replace
        self.assertEqual(
            self.refused("installed-budget")["lastCompletedPhase"], "gateway-and-policy"
        )

    def test_events_refuse_even_after_successful_probes(self):
        self.prepare()
        self.cluster.events.append(dict(reason="Evicted"))
        self.refused("installed-budget")

    def test_final_source_drift_refuses_completion(self):
        self.prepare()
        self.bootstrap.source_digest.side_effect = ["revision", "changed"]
        self.refused("completion")

    def test_floor_breach_prevents_network_mutation(self):
        self.prepare()
        self.memory.return_value = 1024**3
        self.assertEqual(
            self.refused("physical-host-floor")["sampledHostMemoryFloorBytes"], 1024**3
        )
        self.cni.install_apis.assert_not_called()

    def test_missing_evidence_does_not_promote_a_ready_install(self):
        self.prepare()
        with (
            self.assertRaisesRegex(runtime.Failure, "completion"),
            self.provider.attempt(self.target, {}, "boot"),
        ):
            pass
        self.assertFalse(json.loads(self.path.read_text())["installedNetworkQualified"])

    def test_foreign_lifecycle_refused_at_binding(self):
        with self.assertRaisesRegex(ValueError, "same provider source"):
            minimal_network.MinimalNetwork(self.cni, Mock())

    def test_duplicate_initializer_status_cannot_prove_readiness(self):
        self.prepare()

        def duplicate(target, item):
            reports = self.cluster.pods[-1]["status"]["initContainerStatuses"]
            reports.append(reports[0].copy())

        self.cni.wait_controller.side_effect = duplicate
        self.refused("startup-cilium")
        self.checks.traffic.assert_not_called()

    def command(self, *, execute=True, bound=False):
        import io
        from contextlib import redirect_stdout

        from scripts import network as entry
        from scripts.providers.local_kind.minimal_demo import network as legacy

        request = self.root / "request.json"
        if execute:
            request.write_text("{}")
        output = io.StringIO()
        if not bound and type(legacy.provider) is minimal_network.MinimalNetwork:
            self.enterContext(patch.object(legacy.operations, "provider", self.provider))
            self.enterContext(patch.object(legacy.operations, "probes", self.checks))
            main = entry.main
        else:
            main = network.Command(
                self.cni,
                probes.tls.validate_hostname,
                self.checks.workloads,
                Mock(),
                Mock(),
                self.operation.qualify,
            ).main
        with redirect_stdout(output):
            code = main(
                [
                    "qualify",
                    "--profile",
                    "minimal-demo",
                    "--consumer",
                    "qual-net",
                    "--docker-context",
                    "local",
                    "--state-root",
                    str(self.root),
                    "--https-port",
                    "18443",
                    *(
                        ["--request", str(request), "--host-id", "boot", "--execute"]
                        if execute
                        else []
                    ),
                ]
            )
        return code, json.loads(output.getvalue())

    def test_command_preview_discloses_required_network_asset_downloads(self):
        self.prepare(real_download=True)
        self.cni.lifecycle.profiles.configuration.return_value = {}
        with asset_http.environment(self.asset_dir, mode="count"):
            code, preview = self.command(execute=False, bound=True)
            self.assertEqual(code, 0)
            self.assertFalse(self.path.exists())
            self.bootstrap.network_operation.assert_not_called()
            self.assertFalse(list(self.asset_dir.glob("transfer-*")))
            with patch.object(
                network.Assets,
                "render_accounted",
                side_effect=ValueError("fixture stopped after asset reads"),
            ):
                code, result = self.command(bound=True)
            self.assertEqual(code, 1)
            self.assertEqual(result["failure"]["phase"], "network-assets")
        self.assertEqual(len(list(self.asset_dir.glob("transfer-*"))), 24)
        self.cni.install_apis.assert_not_called()
        self.assertIn("required host-side HTTPS downloads", preview["mutations"])
        self.assertIn("24 assets", preview["mutations"])
        self.assertIn("separately pre-staged images", preview["mutations"])

    def test_command_success_reports_only_network_qualification(self):
        self.prepare()
        code, result = self.command()
        self.assertEqual(code, 0)
        self.assertEqual(result, json.loads(self.path.read_text()))
        self.assertTrue(result["installedNetworkQualified"])
        self.assertFalse(result["installedAcceptance"])

    def test_command_failure_matches_the_private_checkpoint(self):
        self.prepare()
        self.checks.tls.side_effect = ValueError("sensitive certificate")
        code, result = self.command()
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"], json.loads(self.path.read_text())["failure"])
        self.assertEqual(result["failure"]["phase"], "gateway-and-policy")
        self.assertIn("private network qualification receipt", result["receipt"])
        self.assertNotIn("sensitive", str(result))

    def test_existing_volume_blocks_first_write(self):
        self.prepare()
        self.cluster.volumes.append({"kind": "PersistentVolume"})
        self.refused("foundation-admission")
        self.cni.install_apis.assert_not_called()

    def test_foundation_inventory_requires_only_intact_reviewed_workloads(self):
        self.prepare()
        cluster = self.cluster
        for objects, extra, message in (
            (
                cluster.controllers,
                dict(kind="Job", metadata=dict(name="foreign", uid="unknown")),
                "Unexpected controller",
            ),
            (cluster.pods, deepcopy(cluster.pods[-1]), "Incomplete foundation Pod"),
        ):
            with self.subTest(message=message):
                objects.append(extra)
                with self.assertRaisesRegex(ValueError, message):
                    self.provider.foundation(self.target, set(), set(), "selection")
                objects.pop()
        pod = cluster.pods[-1]
        for obj, key, value, message in (
            (
                cluster.controllers[0]["metadata"],
                "deletionTimestamp",
                "now",
                "Terminating controller",
            ),
            (pod["metadata"], "ownerReferences", [], "Unexpected Pod"),
            (pod["spec"], "nodeSelector", {}, "worker placement"),
            (pod["status"], "phase", "Failed", "failed"),
            (pod["spec"], "ephemeralContainers", [{}], "finite budget"),
        ):
            with (
                self.subTest(key=key),
                patch.dict(obj, {key: value}),
                self.assertRaisesRegex(ValueError, message),
            ):
                self.provider.foundation(self.target, set(), set(), "selection")

    def test_original_node_lifetime_required_after_first_controller(self):
        self.prepare()
        before = self.bootstrap.node_metrics.return_value
        after = deepcopy(before)
        after[self.target.name + "-worker"]["cgroupIdentity"] = "replacement"
        self.bootstrap.node_metrics.side_effect = [before, after]
        receipt = self.refused("startup-cilium")
        self.assertEqual(receipt["kernelEvidenceByStage"]["cilium"], after)
        self.checks.traffic.assert_not_called()

    def test_peak_over_the_stage_ceiling_stops_before_api_writes(self):
        self.prepare()
        self.bootstrap.node_metrics.return_value[self.target.name + "-worker"][
            "memoryPeakBytes"
        ] = 9 * 1024**3
        self.refused("foundation-admission")
        self.cni.install_apis.assert_not_called()

    def test_source_change_after_admission_prevents_download(self):
        self.prepare()
        self.bootstrap.source_digest.return_value = "different"
        self.refused("network-assets")
        self.cni.assets.download_bounded.assert_not_called()

    def test_staged_digest_mismatch_on_running_pod_refuses_rollout(self):
        self.prepare()

        def change_image(target, item):
            self.cluster.pods[-1]["status"]["containerStatuses"][0]["imageID"] = (
                "sha256:" + "c" * 64
            )

        self.cni.wait_controller.side_effect = change_image
        self.refused("startup-cilium")
        self.checks.traffic.assert_not_called()

    def test_empty_tls_evidence_cannot_promote_a_ready_install(self):
        self.prepare()
        self.checks.tls.return_value = {}
        receipt = self.refused("gateway-and-policy")
        self.assertEqual(receipt["lastCompletedPhase"], "allowed-denied-traffic")

    def test_empty_policy_evidence_stops_before_tls(self):
        self.prepare()
        self.checks.traffic.return_value = {}
        self.refused("allowed-denied-traffic")
        self.checks.tls.assert_not_called()
