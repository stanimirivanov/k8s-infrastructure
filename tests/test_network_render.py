"""Run real Helm on a local fixture with independent inventory and rejection oracles."""

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from src.k8s_infrastructure_provider import network as provider
from src.k8s_infrastructure_provider.isolated import Target
from src.k8s_infrastructure_qualification import network as evidence
from tests.fixtures.network_chart import IMAGE, RELEASE, ROOT, chart, staged


def envelopes(target):
    return {
        role: {"cpuMillicores": 8000, "memoryBytes": 8 * 1024**3}
        for role in ["control-plane", "worker"]
    }


class NetworkRenderTests(unittest.TestCase):
    def setUp(self):
        self.assets = provider.Assets(ROOT, lambda: RELEASE, envelopes)
        self.target = Target("qual-network", "local-engine", ROOT, "isolated-network-local", 18443)

    def test_asset_check_every_profile_with_staged_helm(self):
        data = chart()
        release = staged(data)
        lifecycle = Mock()
        verify = Mock()
        command = provider.Command(
            provider.Network(self.assets, lifecycle, Mock()),
            evidence.tls.validate_hostname,
            lambda t: evidence.fixtures.workloads(t, images=release["probes"]),
            verify,
            Mock(),
            Mock(),
        )
        with (
            patch.object(provider.Assets, "selection", return_value=release),
            patch.object(provider.Assets, "download", return_value=(data, [])),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(command.main(["asset-check"]), 0, output.getvalue())
        verify.assert_called_once()
        lifecycle.profiles.scheduler_envelopes.assert_not_called()
        self.assertIn("minimalDemoResourceEnvelope", output.getvalue())
        self.assertIn("isolated-network-local: 0 APIs, 6 resources", output.getvalue())

    def test_controller_inventory_ownership_and_rejected_authority(self):
        data = chart()
        crds = [dict(metadata=dict(name="example"))]
        shared, docs = self.assets.render(
            self.target, data, crds, release=staged(data), gateway_node_labels={"node": "sut"}
        )
        self.assertNotIn("labels", crds[0]["metadata"])
        by_kind = {d["kind"]: d for d in docs}
        self.assertEqual(
            shared[0]["metadata"]["labels"], self.assets.labels(self.target, release=staged(data))
        )
        self.assertEqual(by_kind["ConfigMap"]["data"]["host"], self.target.name + "-control-plane")
        self.assertEqual(
            [rule["verbs"] for rule in by_kind["ClusterRole"]["rules"]], [["get"], ["list"]]
        )
        self.assertEqual(
            set(provider.resources.controllers(docs)), {"cilium", "cilium-operator", "cilium-envoy"}
        )
        for item, reason in [
            (dict(kind="Service", spec={"externalIPs": ["127.0.0.1"]}), "private"),
            (dict(kind="RoleBinding", roleRef=dict(name="cluster-admin")), "Cluster-admin"),
            (
                dict(
                    kind="ClusterRole",
                    rules=[dict(resources=["customresourcedefinitions"], verbs=["patch"])],
                ),
                "compete",
            ),
        ]:
            with self.assertRaisesRegex(ValueError, reason):
                provider.compat.validate_rendered(
                    [*docs, dict(metadata=dict(name="bad"), **item)], {IMAGE}
                )
        for item, key, value, reason in [
            (by_kind["ConfigMap"]["data"], "skip-crd-creation", "false", "schemas"),
            (by_kind["ConfigMap"]["data"], "enable-policy", "never", "required configuration"),
            (by_kind["Deployment"]["spec"], "replicas", 2, "one operator"),
            (by_kind["GatewayClass"]["spec"], "controllerName", "other", "implementation"),
            (
                by_kind["Deployment"]["spec"]["template"]["spec"]["containers"][0],
                "image",
                "other",
                "digests",
            ),
            (
                by_kind["Deployment"]["spec"]["template"]["spec"]["containers"][0],
                "resources",
                {},
                "envelope",
            ),
        ]:
            with patch.dict(item, {key: value}), self.assertRaisesRegex(ValueError, reason):
                provider.compat.validate_rendered(docs, {IMAGE})

    def test_competing_schema_writers_or_generated_secrets_refused(self):
        for extra, reason in [
            (dict(kind="Secret", metadata=dict(name="generated")), "Secret"),
            (
                dict(
                    kind="ClusterRole",
                    metadata=dict(name="bad"),
                    rules=[dict(resources=["customresourcedefinitions", "pods"])],
                ),
                "mixed CRD",
            ),
        ]:
            data = chart(extra)
            with self.assertRaisesRegex(ValueError, reason):
                self.assets.render(self.target, data, [], release=staged(data))
        with self.assertRaisesRegex(ValueError, "Helm render failed"):
            self.assets.render(self.target, b"invalid", [], release=staged(b"invalid"))
