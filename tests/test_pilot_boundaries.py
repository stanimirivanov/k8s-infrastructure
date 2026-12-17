"""Refuse foreign plans, private state redirects and unverified laptop identities."""

import hashlib
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from scripts import iac_pilot_runtime as pilot
from scripts import iac_pilot_state as state


class PilotBoundaries(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.target = state.Target(self.home / "kind-74")
        self.lock = self.enterContext(self.target.locked())
        self.native = self.enterContext(patch("scripts.local_kind.run"))
        self.runtime = pilot.Runtime(self.target, self.lock)

    def test_native_show_rejects_nonpilot_and_incomplete_plans(self):
        name = self.target.name
        item = {
            "address": "kind_cluster.pilot",
            "mode": "managed",
            "provider_name": "registry.terraform.io/elioseverojunior/kind",
            "change": {"actions": ["create"], "after": {"name": name}},
        }
        plan = {
            "format_version": "1.2",
            "errored": False,
            "variables": {"cluster_name": {"value": name}},
            "resource_changes": [item],
        }
        path = self.home / "plan"
        for change in (
            {"errored": True},
            {"complete": False},
            {"deferred_changes": [{}]},
            {"resource_changes": []},
            {"resource_changes": [item, item]},
            {"resource_changes": [dict(item, address="kind_cluster.baseline")]},
            {"resource_drift": "invalid"},
        ):
            self.native.return_value = json.dumps(plan | change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.runtime.inspect(path, "create")
            self.assertEqual(self.native.call_args.args[0][2:], ["show", "-json", str(path)])
            self.assertIsNone(self.native.call_args.kwargs["hold_lock"])
        with self.assertRaises(ValueError):
            pilot.validate_plan(plan, "create", "registered-target")
        with self.assertRaisesRegex(ValueError, "separate workflow"):
            pilot.validate_plan(plan, "destroy", "perfeng-retained-434")

    def test_shared_redirected_and_nonprivate_files_are_not_approvals(self):
        saved = self.target.directory / "create.tfplan"
        state.store(saved, b"approved")
        with self.assertRaises(ValueError):
            state.read_file(saved, maximum=7)
        other = self.home / "other"
        other.hardlink_to(saved)
        with self.assertRaises(ValueError):
            state.read_file(saved)
        other.unlink()
        other.symlink_to(saved)
        with self.assertRaises(ValueError):
            state.read_file(other)
        with self.assertRaises(ValueError):
            state.private_directory(other)
        saved.chmod(0o644)
        with self.assertRaises(ValueError), self.runtime.staged_plan(saved):
            self.fail("staged a shared plan")
        self.native.assert_not_called()

    def test_foreign_state_cannot_establish_ownership(self):
        for resources in ([{}, {}], [{"name": "baseline"}]):
            state.store(self.target.state, json.dumps({"resources": resources}).encode())
            with self.assertRaises(ValueError):
                self.runtime.exists_in_state()
        self.native.assert_not_called()

    def test_ambiguous_inventory_is_not_vacancy(self):
        name = self.target.name
        row = f"{'a' * 64} {name}-worker {name}"
        for output in (
            "malformed",
            f"{row}\n{row}",
            f"{'a' * 64} other {name}",
            f"{'a' * 64} {name}-worker",
        ):
            self.native.return_value = output
            with self.subTest(output=output), self.assertRaises(ValueError):
                self.runtime.nodes()

    def test_remote_endpoint_stops_before_engine_inventory(self):
        self.native.return_value = '"ssh://other"'
        with self.assertRaisesRegex(ValueError, "default local Docker daemon"):
            self.runtime.docker_info()
        self.native.assert_called_once()

    def test_unreachable_cluster_can_only_be_observed(self):
        row = f"{'a' * 64} {self.target.name}-worker {self.target.name}"
        self.native.side_effect = [row, "{}", row, "{}"]
        self.assertEqual(
            self.runtime.snapshot(cluster_uid=True, tolerate_unreachable=True)["uid"], "unreachable"
        )
        with self.assertRaisesRegex(ValueError, "unexpected Kubernetes context"):
            self.runtime.snapshot(cluster_uid=True)
        self.assertFalse(self.target.kubeconfig.exists())

    def test_publish_requires_a_single_loopback_context(self):
        context = self.target.context
        self.native.return_value = json.dumps({"current-context": context})
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.runtime.publish_config()
        self.native.return_value = json.dumps(
            {
                "current-context": context,
                "contexts": [{"name": context, "context": {"cluster": context, "user": context}}],
                "clusters": [
                    {
                        "name": context,
                        "cluster": {
                            "server": "https://127.0.0.1:65536",
                            "certificate-authority-data": "fixture",
                        },
                    }
                ],
                "users": [
                    {
                        "name": context,
                        "user": {
                            "client-certificate-data": "fixture",
                            "client-key-data": "fixture",
                        },
                    }
                ],
            }
        )
        with self.assertRaisesRegex(ValueError, "loopback TLS"):
            self.runtime.publish_config()
        self.assertFalse(self.target.kubeconfig.exists())

    def test_only_mutation_inherits_the_held_operation_lock(self):
        self.runtime.tofu("apply", "saved.tfplan", write=True)
        options = self.native.call_args.kwargs
        self.assertEqual(options["hold_lock"], self.lock)
        self.assertTrue(
            os.path.samestat(os.fstat(self.lock), (self.target.directory / "operation.lock").stat())
        )
        self.assertEqual(
            options["isolated_environment"]["TF_CLI_CONFIG_FILE"],
            str(self.target.directory / "opentofu.tfrc"),
        )
        self.assertEqual(
            options["isolated_environment"]["KUBECONFIG"],
            str(self.target.directory / "provider.kubeconfig"),
        )

    def test_preflight_reports_capacity_and_only_visible_inotify_descriptors(self):
        proc = self.home / "proc"
        descriptors = proc / "123/fd"
        descriptors.mkdir(parents=True)
        (descriptors / "1").symlink_to("anon_inode:inotify")
        (descriptors / "2").symlink_to("socket:[1]")
        other = Mock()
        other.stat.return_value.st_uid = os.geteuid() + 1
        inaccessible = Mock()
        inaccessible.stat.side_effect = PermissionError()
        vanished = Mock()
        vanished.stat.side_effect = ProcessLookupError()
        info = {"NCPU": 4, "DockerRootDir": str(self.home), "CgroupVersion": "2"}
        with (
            patch.object(
                Path, "glob", return_value=[descriptors.parent, other, inaccessible, vanished]
            ),
            patch.object(Path, "read_text", side_effect=["256", "8192", "MemAvailable: 8192 kB"]),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.runtime.preflight(info)
        self.assertIn("4 CPUs, 8 MiB RAM available", output.getvalue())
        self.assertIn("256 instances, 8192 watches", output.getvalue())
        self.assertIn(
            f"UID {os.geteuid()}: 1 visible inotify FDs, 1 processes inaccessible",
            output.getvalue(),
        )
        with self.assertRaisesRegex(ValueError, "cgroup v2"):
            self.runtime.preflight({"CgroupVersion": 1})
        self.native.assert_not_called()

    def test_wrong_platform_or_missing_daemon_identity_prevents_discovery(self):
        with (
            patch("platform.machine", return_value="other"),
            self.assertRaisesRegex(ValueError, "Linux AMD64"),
        ):
            self.runtime.docker_info()
        self.native.assert_not_called()
        self.native.side_effect = [json.dumps(state.DOCKER_ENDPOINT), "{}"]
        with self.assertRaisesRegex(ValueError, "default local Docker daemon"):
            self.runtime.docker_info()
        self.assertEqual(self.native.call_count, 2)

    def test_initialize_never_runs_unapproved_provider_or_extra_configuration(self):
        package = self.target.directory / "mirror" / pilot.PROVIDER / pilot.PACKAGE
        package.parent.mkdir(parents=True)
        package.write_bytes(b"fixture")
        package.chmod(0o400)
        with self.assertRaisesRegex(ValueError, "mirror archive"):
            self.runtime.initialize()
        extra = self.runtime.work / "extra.auto.tfvars.json"
        extra.write_text("{}")
        with patch.object(pilot.Runtime, "package_digest", hashlib.sha256(b"fixture").hexdigest()):
            with self.assertRaisesRegex(ValueError, "Unexpected OpenTofu configuration"):
                self.runtime.initialize()
            self.native.assert_not_called()
            extra.unlink()
            self.native.return_value = '{"terraform_version":"1.0.0"}'
            with self.assertRaisesRegex(ValueError, "OpenTofu 1.13.10"):
                self.runtime.initialize()
            self.native.assert_called_once()
            self.assertEqual(self.native.call_args.args[0][2:], ["version", "-json"])

    def test_wrong_record_shape_and_uid_are_refused(self):
        with self.assertRaisesRegex(ValueError, "JSON object"):
            state.mapping(b"[]")
        with self.assertRaisesRegex(ValueError, "canonical Kubernetes UID"):
            state.uid("A" * 32)
        with self.assertRaisesRegex(ValueError, "canonical #74 path"):
            state.check_path(
                Path("relative"), directory=False, owner=os.geteuid(), prohibited=0o077
            )

    def test_empty_argo_render_cannot_be_applied(self):
        self.native.return_value = "\n"
        with self.assertRaisesRegex(ValueError, "empty manifest"):
            self.runtime.render_argo()
        self.native.assert_called_once()
