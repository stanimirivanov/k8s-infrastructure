"""Exercise the selected delegated Argo authority through its public package."""

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from src.k8s_infrastructure_provider import delegated_argo as provider
from src.k8s_infrastructure_provider import reference
from src.k8s_infrastructure_provider.isolated import Target
from tests.fixtures.delegated_argo import fixture_assets, fixture_workflow_crd


class AuthorityTests(unittest.TestCase):
    def setUp(self):
        self.target = Target("sample", "local-engine", Path.cwd(), "isolated-argo-local")
        self.delegation = provider.Delegation("sample", ("sample-apps",), ("reviewed",))
        self.assets = provider.Assets(
            lambda: Path(__file__).resolve().parents[1] / provider.compat.SELECTION_PATH
        )
        self.render = provider.Renderer(Mock(return_value=[])).render

    def test_isolated_authority(self):
        assets = fixture_assets()
        shared, docs = self.render(self.delegation, assets)
        other = provider.Delegation("second", ("second-apps",), ("unrelated",))
        second, separate = self.render(other, assets)
        self.assertEqual(shared, second)
        self.assertNotIn("second-", str(docs))
        self.assertNotIn("sample-", str(separate))
        roles = {d["metadata"]["name"]: d for d in docs if d["kind"] == "RoleBinding"}
        for binding, account in [
            ("delegated-argo-role", "argo"),
            ("delegated-argo-server-role", "argo-server"),
        ]:
            self.assertEqual(
                roles[binding]["subjects"],
                [
                    {
                        "kind": "ServiceAccount",
                        "name": account,
                        "namespace": "sample-workflow-system",
                    }
                ],
            )
        self.assertNotIn("ClusterRole", {d["kind"] for d in docs})

    def test_refuse_wrong_subject_and_broader_role(self):
        _, docs = self.render(self.delegation, fixture_assets())
        for kind, field, value in [
            ("RoleBinding", "subjects", [{"kind": "User", "name": "wrong"}]),
            ("Role", "rules", [{"resources": ["*"], "verbs": ["*"]}]),
        ]:
            item = next(
                d for d in docs if d["kind"] == kind and d["metadata"]["name"] == "release-releaser"
            )
            with self.assertRaisesRegex(ValueError, "drift"):
                provider.compat.verify_security(item, item | {field: value})

    def prepare(self):
        self.live = {}
        self.calls = []
        self.lifecycle = Mock()
        self.lifecycle.source_identity.return_value = {}
        self.lifecycle.runtime.incarnation.return_value = "fixture"
        self.database = Mock()
        self.kube = Mock(side_effect=self.api)
        self.fence = Mock(return_value=[])
        self.authority = provider.Authority(
            self.assets,
            provider.Renderer(self.fence),
            self.lifecycle,
            self.database,
            self.kube,
        )
        self.enterContext(
            patch.object(provider.Assets, "download_assets", return_value=fixture_assets())
        )

    def api(self, target, args, items=None, **options):
        self.assertEqual(target, self.target)
        if args[:2] == ["get", "namespace"]:
            return json.dumps(
                {
                    "metadata": {
                        "uid": "owned",
                        "name": args[2],
                        "labels": {
                            "app.kubernetes.io/managed-by": "sample",
                            "k8s-infrastructure.io/consumer": "sample",
                        },
                    }
                }
            )
        if "secret" in args:
            self.assertEqual(args[-1], "jsonpath={.metadata}")
            obj = self.live.get(("Secret", args[4], args[1]))
            return json.dumps(obj["metadata"]) if obj else ""
        if args[0] == "get":
            assert items is not None
            return json.dumps(
                {"items": [self.live[key] for key in map(reference, items) if key in self.live]}
            )
        if args[0] == "apply":
            assert items is not None
            self.assertIn("--server-side", args)
            self.assertNotIn("--force-conflicts", args)
            for item in copy.deepcopy(items):
                self.calls.append(item["kind"])
                item["metadata"].update(generation=1, uid="owned")
                if item["kind"] == "ValidatingAdmissionPolicy":
                    item["status"] = {"observedGeneration": 1}
                self.live[reference(item)] = item
            return ""
        if "workflows" in args:
            return '{"items":[]}'
        if "delete" in args:
            self.assertEqual(json.loads(options["input_data"])["preconditions"], {"uid": "owned"})
            self.calls.append(args[2])
            return ""
        self.assertTrue("wait" in args or "rollout" in args)
        return ""

    def test_apply_observe_and_retain(self):
        self.prepare()
        result = self.authority.apply(self.target, self.delegation)
        self.assertEqual(
            result["liveAuthorizationAndExecution"], "requires separate qualify action"
        )
        self.assertLess(
            self.calls.index("ValidatingAdmissionPolicyBinding"), self.calls.index("RoleBinding")
        )
        self.calls.clear()
        self.assertEqual(self.authority.health(self.target, self.delegation), result)
        self.assertEqual(self.calls, [])
        self.authority.apply(self.target, self.delegation)
        self.assertNotIn("CustomResourceDefinition", self.calls)
        self.calls.clear()
        self.authority.remove(self.target, self.delegation, "sample-local/argo")
        self.assertIn("/rolebindings/", self.calls[0])
        self.assertIn("validatingadmission", self.calls[-1])
        self.assertFalse(
            any("/secrets/" in path or "/customresourcedefinitions/" in path for path in self.calls)
        )

    def test_foreign_or_missing_namespace_prevents_writes(self):
        self.prepare()
        other = provider.Delegation("other", ("other-apps",), ("reviewed",))
        with self.assertRaisesRegex(ValueError, "exact consumer"):
            self.authority.apply(self.target, other)
        self.kube.assert_not_called()
        self.kube.side_effect = None
        self.kube.return_value = "{}"
        opted = provider.Delegation("sample", ("sample-apps",), ("reviewed",), ("sample-apps",))
        with self.assertRaisesRegex(ValueError, "Missing consumer"):
            self.authority.apply(self.target, opted)
        self.database.health.assert_called_once_with(self.target, ("sample-apps",))
        self.assertEqual(self.kube.call_count, 1)

    def test_generation_and_scope_must_be_current(self):
        self.prepare()
        _, docs = self.render(self.delegation, fixture_assets())
        policy = next(item for item in docs if item["kind"] == "ValidatingAdmissionPolicy")
        self.live[reference(policy)] = copy.deepcopy(policy)
        with (
            patch("time.monotonic", side_effect=[0, 61]),
            self.assertRaisesRegex(ValueError, "timed out"),
        ):
            self.authority.verify_admission(self.target, [policy])
        actual = self.live[reference(policy)]
        actual["status"] = {"typeChecking": {"expressionWarnings": [{}]}}
        with self.assertRaisesRegex(ValueError, "type checking failed"):
            self.authority.verify_admission(self.target, [policy])
        actual["metadata"]["generation"] = 2
        actual["status"] = {"observedGeneration": 2}
        actual["spec"]["matchConstraints"]["excludeResourceRules"] = [{}]
        with self.assertRaisesRegex(ValueError, "narrowed"):
            self.authority.verify_admission(self.target, [policy])

    def test_added_crd_fields_are_denied_or_refused(self):
        crd = fixture_workflow_crd()
        spec = crd["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]
        spec["properties"]["futureOverride"] = {}
        expr = provider.compat.admission(self.delegation, crd)[0]["spec"]["validations"][0][
            "expression"
        ]
        self.assertIn("!has(object.spec.futureOverride)", expr)
        self.assertIn('["reviewed"]', expr)
        spec["additionalProperties"] = True
        with self.assertRaisesRegex(ValueError, "closed structural"):
            provider.compat.admission(self.delegation, crd)

    def test_cli_routes_and_offline_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "delegation.json"
            path.write_text(
                json.dumps(
                    {
                        "consumer": "sample",
                        "workloadNamespaces": ["sample-apps"],
                        "approvedTemplates": ["reviewed"],
                    }
                )
            )
            args = [
                "--consumer",
                "sample",
                "--docker-context",
                "local-engine",
                "--profile",
                "isolated-argo-local",
                "--state-root",
                tmp,
                "--delegation",
                str(path),
            ]
            operations = Mock(assets=self.assets)
            qualify = Mock(return_value={})
            command = provider.Command(operations, qualify)
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(command.main(["apply", *args]), 0)
            self.assertEqual(json.loads(output.getvalue())["execution"], "not-performed")
            operations.apply.assert_not_called()
            for action, operation in [
                ("health", operations.health),
                ("apply", operations.apply),
                ("remove", operations.remove),
                ("qualify", qualify),
            ]:
                operation.return_value = {}
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(command.main([action, *args, "--execute"]), 0)
                operation.assert_called_once()
            path.write_text("private-input")
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(command.main(["handoff", *args]), 1)
                self.assertEqual(command.main(["apply"]), 1)
                path.unlink()
                self.assertEqual(command.main(["apply", *args]), 1)
            self.assertNotIn("private-input", output.getvalue())

    def test_missing_admission_binding_stops_before_role_grants(self):
        self.prepare()

        def missing(*args, **kwargs):
            result = self.api(*args, **kwargs)
            self.live.pop(
                ("ValidatingAdmissionPolicyBinding", "sample-argo-submission", None), None
            )
            return result

        self.kube.side_effect = missing
        with self.assertRaisesRegex(ValueError, "missing"):
            self.authority.apply(self.target, self.delegation)
        self.assertNotIn("RoleBinding", self.calls)

    def test_bad_release_inventory_stops_before_transfer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pins.json"
            selected = provider.Assets(lambda: path)
            for name in ("argocd", "argocd-apis", "workflows"):
                for bad in (None, {"sha256": "changed"}):
                    pins = self.assets.selection()
                    invalid = pins | {name: bad}
                    path.write_text(json.dumps(invalid))
                    with (
                        self.subTest(name=name, bad=bad),
                        self.assertRaisesRegex(ValueError, "official"),
                    ):
                        selected.selection()
            path.write_text("{}")
            with self.assertRaisesRegex(ValueError, "inventory"):
                selected.selection()
            pins = self.assets.selection()
            cd = pins["argocd"]
            cd["url"] = cd["url"].replace(cd["version"], "v0.0.1")
            cd["version"] = "v0.0.1"
            path.write_text(json.dumps(pins))
            with self.assertRaisesRegex(ValueError, "versions"):
                selected.selection()

    def test_asset_check_uses_both_overlays_without_kubernetes(self):
        self.prepare()
        command = provider.Command(self.authority, Mock())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(command.main(["asset-check"]), 0)
        self.fence.assert_called_once()
        self.kube.assert_not_called()
