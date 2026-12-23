"""Consumer identity, refusal and recovery tests without a live Docker/cluster dependency."""

import copy
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml

from scripts.local_kind import run
from scripts.providers.local_kind.capacity import cli as capacity
from scripts.providers.local_kind.cli import main
from scripts.providers.local_kind.lifecycle import operations as lifecycle
from scripts.providers.local_kind.profile import (
    LABEL,
    Target,
    configuration,
    identity,
    load_profile,
)
from scripts.providers.local_kind.runtime import operations as runtime
from scripts.providers.local_kind.state import operations as state

UID = "b0d8f12d-42ad-4eea-9303-ffaba205b01b"
ENDPOINT = "unix:///var/run/docker.sock"


def nodes(target):
    return {
        f"{target.name}-{role}": {
            "id": char * 64,
            "name": f"/{target.name}-{role}",
            "cluster": target.name,
            "role": role,
            "image": load_profile(name=target.profile)["nodeImage"],
            "memory": budget["memoryBytes"],
            "cpu": budget["cpus"] * 10**9,
            "pids": 2048,
        }
        for (role, budget), char in zip(
            load_profile(name=target.profile)["nodes"].items(), "ab", strict=True
        )
    }


def ready(target):
    return {
        "items": [
            {
                "metadata": {
                    "name": name,
                    "labels": {
                        LABEL: target.consumer,
                        "k8s-infrastructure.io/role": name.removeprefix(f"{target.name}-"),
                        "kubernetes.io/os": "linux",
                        "kubernetes.io/arch": "amd64",
                    },
                },
                "status": {
                    "conditions": [
                        {"type": "Ready", "status": "True"},
                        *[
                            {"type": name, "status": "False"}
                            for name in ("MemoryPressure", "DiskPressure", "PIDPressure")
                        ],
                    ],
                    "nodeInfo": {"kubeletVersion": "v1.35.0"},
                    "capacity": {"cpu": "4", "memory": "16Gi"},
                    "allocatable": {
                        "cpu": f"{load_profile(name=target.profile)['nodes'][name.removeprefix(f'{target.name}-')]['cpus'] * 1000 - 250}m",
                        "memory": str(
                            load_profile(name=target.profile)["nodes"][
                                name.removeprefix(f"{target.name}-")
                            ]["memoryBytes"]
                            - 612 * 1024**2
                        ),
                        "pods": "110",
                    },
                },
            }
            for name in nodes(target)
        ]
    }


class ConsumerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.target = Target("fleetiq", "local-engine", self.root)

    def mock_runtime(self, *, existing=True):
        stack = ExitStack()
        self.addCleanup(stack.close)

        def output(_target, args, **_kwargs):
            selected = next((arg[3:] for arg in args if arg.startswith("id=")), None)
            if "ps" in args and selected:
                return selected if existing else ""
            if "rev-parse" in args:
                return "c" * 40
            return ""

        def kubectl(_target, args):
            return json.dumps(ready(self.target)) if args[:2] == ["get", "nodes"] else ""

        mocks = {"capacity": stack.enter_context(patch.object(capacity, "configure"))}
        selections: dict[str, dict[str, Any]] = {
            "prerequisites": {"return_value": ENDPOINT},
            "clusters": {"return_value": [self.target.name] if existing else []},
            "node_identity": {"return_value": nodes(self.target)},
            "inspect_node": {"side_effect": lambda target, reference, name: nodes(target)[name]},
            "verify_context": {},
            "incarnation": {"return_value": UID},
            "kubectl": {"side_effect": kubectl},
            "command": {"side_effect": output},
            "tools": {"return_value": {"kind": "v0.31.0", "kubectl": "v1.36.4", "docker": {}}},
        }
        for name, options in selections.items():
            mocks[name] = stack.enter_context(patch.object(runtime, name, **options))
        return mocks

    def reserve_ready(self):
        record = state.reserve(self.target, ENDPOINT)
        record.update(
            phase="ready",
            incarnation=UID,
            nodeIds={name: value["id"] for name, value in nodes(self.target).items()},
        )
        state.save(self.target, record)
        return record

    def test_creation_waits_for_ready_node_taints_to_converge(self):
        pending = ready(self.target)
        pending["items"][1]["spec"] = {
            "taints": [{"key": "node.kubernetes.io/not-ready", "effect": "NoSchedule"}]
        }
        with (
            patch.object(
                runtime,
                "kubectl",
                side_effect=[json.dumps(pending), json.dumps(ready(self.target))],
            ),
            patch.object(time, "sleep") as sleep,
            redirect_stdout(io.StringIO()),
        ):
            observed = runtime.read_readiness(self.target, wait=True)
        self.assertEqual(len(observed), 2)
        sleep.assert_called_once()

    def test_creation_wait_is_bounded_and_health_does_not_wait(self):
        pending = ready(self.target)
        pending["items"][1]["spec"] = {
            "taints": [{"key": "unqualified-placement", "effect": "NoSchedule"}]
        }
        with (
            patch.object(runtime, "kubectl", return_value=json.dumps(pending)),
            patch.object(time, "monotonic", side_effect=[0, 0, 91]),
            patch.object(time, "sleep") as sleep,
            redirect_stdout(io.StringIO()),
            self.assertRaisesRegex(ValueError, "blocking taint"),
        ):
            runtime.read_readiness(self.target, wait=True)
        sleep.assert_called_once()
        with (
            patch.object(runtime, "kubectl", return_value=json.dumps(pending)),
            patch.object(time, "sleep") as sleep,
            self.assertRaisesRegex(ValueError, "blocking taint"),
        ):
            runtime.read_readiness(self.target)
        sleep.assert_not_called()

    def test_creation_readiness_does_not_retry_command_or_parse_failures(self):
        for response in [ValueError("command failed"), "invalid JSON"]:
            options: dict[str, Any] = (
                {"side_effect": response}
                if isinstance(response, Exception)
                else {"return_value": response}
            )
            with (
                patch.object(runtime, "kubectl", **options) as command,
                patch.object(time, "sleep") as sleep,
                self.assertRaises(ValueError),
            ):
                runtime.read_readiness(self.target, wait=True)
            command.assert_called_once()
            sleep.assert_not_called()

    def test_full_profile_capability_previews_are_offline(self):
        from scripts.capabilities.database import cli as database
        from scripts.capabilities.delegated_argo import cli as delegated_argo
        from scripts.capabilities.network import cli as network
        from scripts.providers.local_kind import cli as consumer_kind

        full = Target("neutral", "local-engine", self.root, "isolated-network-full-local", 18443)
        delegation = self.root / "delegation.json"
        delegation.write_text(
            json.dumps(
                {
                    "consumer": "neutral",
                    "workloadNamespaces": ["neutral-apps"],
                    "approvedTemplates": ["release-check"],
                }
            ),
            encoding="utf-8",
        )
        common = [
            "--profile",
            full.profile,
            "--consumer",
            full.consumer,
            "--docker-context",
            full.docker_context,
            "--state-root",
            str(self.root),
            "--https-port",
            "18443",
        ]
        for module in (consumer_kind, database, delegated_argo, network):
            args = ["handoff", *common]
            if module is delegated_argo:
                args += ["--delegation", str(delegation)]
            with (
                self.subTest(module=module.__name__),
                patch.object(runtime, "command") as command,
                patch.object(state, "load") as private_read,
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(module.main(args), 0)
                result = json.loads(output.getvalue())
                self.assertEqual(result["execution"], "not-performed")
                command.assert_not_called()
                private_read.assert_not_called()
        self.assertFalse(full.directory.exists())

    def test_predecessor_profile_digests_are_unchanged(self):
        expected = {
            "isolated-local": "6fbed03f2057aac02c6450d30827b792db63bdd20630c61d32d279e3027e9e8e",
            "isolated-argo-local": "711de381bac782ac1063ed7d6403567ec1f066327822d6d1782fb92728e2a9e3",
            "isolated-network-local": "7c3fec90227a128cc6143dcff83e62d3c5cd4a64c1467f046e566575441d89de",
        }
        for profile, digest in expected.items():
            target = Target(
                "neutral",
                "local-engine",
                self.root,
                profile,
                18443 if profile == "isolated-network-local" else None,
            )
            self.assertEqual(identity(target)["profileDigest"], f"sha256:{digest}")

    def test_full_profile_cannot_adopt_retained_network_owner_or_changed_port(self):
        old = Target("fleetiq", "local-engine", self.root, "isolated-network-local", 18443)
        full = Target("fleetiq", "local-engine", self.root, "isolated-network-full-local", 18443)
        record = state.reserve(old, ENDPOINT)
        before = old.path("owner.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "profile/context mismatch"):
            state.load(full)
        with (
            patch.object(runtime, "command") as command,
            self.assertRaisesRegex(ValueError, "profile/context mismatch"),
        ):
            lifecycle.health(full)
        command.assert_not_called()
        self.assertEqual(old.path("owner.json").read_bytes(), before)
        self.assertEqual(state.load(old), record)
        other_root = self.root / "fresh"
        other_root.mkdir(mode=0o700)
        full = Target("neutral", "local-engine", other_root, full.profile, 18443)
        state.reserve(full, ENDPOINT)
        changed = Target("neutral", "local-engine", other_root, full.profile, 19443)
        with self.assertRaisesRegex(ValueError, "profile/context mismatch"):
            state.load(changed)

    def test_full_creation_requires_eight_cpu_twenty_four_gib_before_reservation(self):
        self.target = Target(
            "neutral", "local-engine", self.root, "isolated-network-full-local", 18443
        )
        for cpus, memory in ((4, 24 * 1024**3), (8, 24 * 1024**3 - 1), (8, 24 * 1024**3)):
            info = json.dumps(
                {"os": "linux", "architecture": "amd64", "cpus": cpus, "memory": memory}
            )
            with (
                self.subTest(cpus=cpus, memory=memory),
                patch.object(runtime, "command", side_effect=["kind v0.31.0", info]),
                patch.object(runtime, "engine", return_value=ENDPOINT),
                patch.object(state, "reserve") as reserve,
            ):
                if cpus < 8 or memory < 24 * 1024**3:
                    with self.assertRaisesRegex(ValueError, "headroom minimums"):
                        lifecycle.create(self.target)
                    reserve.assert_not_called()
                else:
                    self.assertEqual(runtime.prerequisites(self.target, creating=True), ENDPOINT)
        self.assertFalse(self.target.directory.exists())

    def test_full_creation_orders_caps_capacity_cni_then_readiness(self):
        self.target = Target(
            "neutral", "local-engine", self.root, "isolated-network-full-local", 18443
        )
        mocks = self.mock_runtime(existing=False)
        events = []

        def capacity(_target):
            updates = [c.args[1] for c in mocks["command"].call_args_list if "update" in c.args[1]]
            self.assertEqual(len(updates), 2)
            budgets = load_profile(name=self.target.profile)["nodes"]
            for args, role in zip(updates, budgets, strict=True):
                self.assertEqual(args[args.index("--cpus") + 1], "4")
                self.assertEqual(
                    args[args.index("--memory") + 1], str(budgets[role]["memoryBytes"])
                )
                self.assertEqual(
                    args[args.index("--memory-swap") + 1], str(budgets[role]["memoryBytes"])
                )
            events.append("capacity")

        mocks["capacity"].side_effect = capacity
        with (
            patch("scripts.capabilities.network.runtime.listener_available") as listener,
            patch(
                "scripts.capabilities.network.runtime.install",
                side_effect=lambda _: events.append("cni"),
            ),
            patch.object(lifecycle, "finish_creation", return_value={}) as finish,
        ):
            lifecycle.create(self.target)
        self.assertEqual(events, ["capacity", "cni"])
        listener.assert_called_once_with(self.target)
        finish.assert_called_once()
        create = next(c.args[1] for c in mocks["command"].call_args_list if "create" in c.args[1])
        self.assertEqual(create[create.index("--wait") + 1], "0s")
        self.assertEqual(state.load(self.target)["phase"], "provisioned")

    def test_full_handoff_reports_envelopes_and_no_full_stack_acceptance(self):
        self.target = Target(
            "neutral", "local-engine", self.root, "isolated-network-full-local", 18443
        )
        self.reserve_ready()
        self.mock_runtime()
        result = lifecycle.health(self.target)
        expected = {"control-plane": 5532, "worker": 13724}
        for node in result["nodeAllocatable"]:
            self.assertEqual(node["schedulerEnvelope"]["cpuMillicores"], 3750)
            self.assertEqual(
                node["schedulerEnvelope"]["memoryBytes"], expected[node["role"]] * 1024**2
            )
        self.assertIn(
            "full-installation capacity and performance", result["capabilitiesNotQualified"]
        )
        changed = ready(self.target)
        changed["items"][1]["status"]["allocatable"]["memory"] = "3484Mi"
        with self.assertRaises(ValueError):
            runtime.check_readiness(self.target, changed)
        wrong = nodes(self.target)
        wrong[f"{self.target.name}-worker"]["memory"] = 4 * 1024**3
        with self.assertRaises(ValueError):
            runtime.verify_nodes(wrong, profile=self.target.profile)

    def test_profiles_are_distinct_and_preserve_reserved_perfeng_identity(self):
        other = Target("future-project", "local-engine", self.root)
        self.assertNotEqual(other.name, self.target.name)
        self.assertNotEqual(other.path("kubeconfig"), self.target.path("kubeconfig"))
        self.assertEqual(
            configuration(self.target)["networking"], {"apiServerAddress": "127.0.0.1"}
        )
        self.assertEqual(len(configuration(self.target)["nodes"]), 2)
        for consumer in ["perfeng", "perfeng-local", "FleetIQ", "../outside", "", "a" * 33]:
            with self.subTest(consumer=consumer), self.assertRaises(ValueError):
                Target(consumer, "local-engine", self.root)
        with self.assertRaises(ValueError):
            Target("fleetiq", "ssh://outside", self.root)

    def test_profile_changes_fail_closed(self):
        profile = load_profile()
        for key in ["unknown", "minimumEngine", "nodeImage", "version"]:
            changed = copy.deepcopy(profile)
            changed[key] = True if key == "version" else "unreviewed"
            file = self.root / "profile.yaml"
            file.write_text(yaml.safe_dump(changed), encoding="utf-8")
            with self.subTest(key=key), self.assertRaises(ValueError):
                load_profile(file)

    def test_argo_profile_is_explicit_and_cannot_adopt_the_base_owner_record(self):
        larger = Target("fleetiq", "local-engine", self.root, "isolated-argo-local")
        base = load_profile()
        argo = load_profile(name=larger.profile)
        self.assertEqual(base["nodes"]["control-plane"], {"cpus": 1, "memoryBytes": 2 * 1024**3})
        self.assertEqual(argo["nodes"]["control-plane"], {"cpus": 2, "memoryBytes": 4 * 1024**3})
        self.assertEqual(base["nodes"]["worker"], argo["nodes"]["worker"])
        runtime.verify_nodes(nodes(larger), profile=larger.profile)
        with self.assertRaises(ValueError):
            runtime.verify_nodes(nodes(self.target), profile=larger.profile)
        with self.assertRaises(ValueError):
            runtime.verify_nodes(nodes(larger))
        self.assertNotEqual(
            identity(self.target)["profileDigest"], identity(larger)["profileDigest"]
        )
        state.reserve(self.target, ENDPOINT)
        with self.assertRaisesRegex(ValueError, "profile/context mismatch"):
            state.load(larger)
        with self.assertRaises(ValueError):
            Target("fleetiq", "local-engine", self.root, "arbitrary-unbounded")

    def test_all_previews_are_offline_and_do_not_read_or_create_private_state(self):
        for action in ("up", "ensure", "health", "handoff", "down"):
            with (
                patch.object(runtime, "command") as command,
                patch.object(state, "load") as private_read,
                patch.object(state, "reserve") as reservation,
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(
                    main(
                        [
                            action,
                            "--profile",
                            "isolated-local",
                            "--consumer",
                            "fleetiq",
                            "--docker-context",
                            "local-engine",
                            "--state-root",
                            str(self.root),
                        ]
                    ),
                    0,
                )
                self.assertEqual(json.loads(output.getvalue())["execution"], "not-performed")
                command.assert_not_called()
                reservation.assert_not_called()
                private_read.assert_not_called()
        self.assertFalse(self.target.directory.exists())

    def test_ownership_record_is_exclusive_and_binds_profile_context_and_configuration(self):
        record = state.reserve(self.target, ENDPOINT)
        self.assertEqual(state.load(self.target), record)
        with self.assertRaises(ValueError):
            state.reserve(self.target, ENDPOINT)
        other = Target("fleetiq", "different-engine", self.root)
        with self.assertRaises(ValueError):
            state.load(other)
        self.target.path("kind.yaml").write_text("name: foreign", encoding="utf-8")
        with self.assertRaises(ValueError):
            state.load(self.target)

    def test_redirected_private_directory_is_rejected(self):
        destination = self.root / "outside"
        destination.mkdir()
        self.target.directory.symlink_to(destination, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.target.path("owner.json")
        self.target.directory.unlink()

    def test_capacity_setup_runs_after_caps_and_failure_retains_partial_identity(self):
        mocks = self.mock_runtime(existing=False)

        def refuse(_target):
            updates = [c for c in mocks["command"].call_args_list if "update" in c.args[1]]
            self.assertEqual(len(updates), 2)
            self.assertEqual(state.load(self.target)["phase"], "provisioned")
            raise ValueError("capacity reconciliation failed")

        mocks["capacity"].side_effect = refuse
        with self.assertRaisesRegex(ValueError, "capacity reconciliation failed"):
            lifecycle.create(self.target)
        self.assertEqual(state.load(self.target)["phase"], "partial")
        self.assertEqual(state.load(self.target)["incarnation"], UID)

    def test_creation_records_identity_and_bounds_only_its_owned_node_ids(self):
        mocks = self.mock_runtime(existing=False)
        observed = lifecycle.create(self.target)
        record = state.load(self.target)
        self.assertEqual(record["phase"], "ready")
        mocks["capacity"].assert_called_once_with(self.target)
        self.assertEqual(observed["incarnation"], UID)
        self.assertEqual(observed["baseReadiness"], "observed")
        self.assertIn("network policy", observed["capabilitiesNotQualified"])
        updates = [
            call.args[1] for call in mocks["command"].call_args_list if "update" in call.args[1]
        ]
        self.assertEqual(len(updates), 2)
        self.assertEqual({args[-1] for args in updates}, {"a" * 64, "b" * 64})
        self.assertFalse(any("rm" in call.args[1] for call in mocks["command"].call_args_list))

    def test_existing_cluster_is_never_adopted(self):
        self.mock_runtime()
        with self.assertRaises(ValueError):
            lifecycle.create(self.target)
        self.assertFalse(self.target.directory.exists())

    def test_failed_creation_is_retained_and_never_auto_deleted(self):
        mocks = self.mock_runtime(existing=False)
        mocks["command"].side_effect = ValueError("safe dependency failure")
        with self.assertRaises(ValueError):
            lifecycle.create(self.target)
        self.assertEqual(state.load(self.target)["phase"], "partial")
        self.assertEqual(mocks["command"].call_count, 1)
        self.assertNotIn("delete", mocks["command"].call_args.args[1])

    def test_wrong_incarnation_nodes_endpoint_and_partial_state_block_access(self):
        self.reserve_ready()
        mocks = self.mock_runtime()
        for name, value in [
            ("incarnation", "changed"),
            ("node_identity", {}),
            ("prerequisites", "unix:///different"),
        ]:
            with patch.object(runtime, name, return_value=value), self.assertRaises(ValueError):
                lifecycle.owned(self.target)
        record = state.load(self.target)
        record["phase"] = "partial"
        state.save(self.target, record)
        mocks["command"].reset_mock()
        with self.assertRaises(ValueError):
            lifecycle.health(self.target)
        mocks["command"].assert_not_called()

    def test_bad_owner_stops_execution_before_discovery_or_reservation(self):
        self.reserve_ready()
        path = self.target.path("owner.json")
        valid = path.read_bytes()
        args = [
            "--profile",
            self.target.profile,
            "--consumer",
            self.target.consumer,
            "--docker-context",
            self.target.docker_context,
            "--state-root",
            str(self.root),
            "--execute",
        ]

        def snapshot():
            return {
                p: (p.stat().st_mode, p.stat().st_ino, p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob("*")
            }

        for data in (
            valid.replace(b'"phase"', b'"phase":"private-marker","phase"'),
            b'{"private-marker":',
            b"\xff",
            b"[" * 2000 + b"]" * 2000,
        ):
            path.write_bytes(data)
            before = snapshot()
            for action in ("ensure", "up", "health", "handoff"):
                with (
                    self.subTest(action=action),
                    patch.object(runtime, "prerequisites", side_effect=AssertionError("discovery")),
                    patch.object(runtime, "command", side_effect=AssertionError("command")),
                    patch.object(state, "reserve", side_effect=AssertionError("reservation")),
                    redirect_stdout(io.StringIO()) as out,
                    redirect_stderr(io.StringIO()) as err,
                ):
                    self.assertEqual(main([action, *args]), 1)
                    self.assertEqual(err.getvalue(), "")
                    self.assertIn("inspect", out.getvalue())
                    self.assertLess(len(out.getvalue()), 160)
                    self.assertNotIn("private-marker", out.getvalue())
                    self.assertNotIn(str(self.root), out.getvalue())
                    self.assertEqual(snapshot(), before)

    def test_ensure_reuses_only_a_complete_healthy_identity(self):
        self.reserve_ready()
        self.mock_runtime()
        with patch.object(lifecycle, "health", return_value={"owned": True}) as health:
            self.assertEqual(lifecycle.ensure(self.target), {"owned": True})
            health.assert_called_once_with(self.target)

    def test_ensure_refuses_missing_or_orphaned_identity(self):
        mocks = self.mock_runtime()
        with self.assertRaises(ValueError):
            lifecycle.ensure(self.target)
        state.reserve(self.target, ENDPOINT)
        mocks["clusters"].return_value = []
        with self.assertRaises(ValueError):
            lifecycle.ensure(self.target)

    def test_removal_requires_confirmation_before_any_command(self):
        with patch.object(runtime, "command") as command, self.assertRaises(ValueError):
            lifecycle.down(self.target, "perfeng-local")
        command.assert_not_called()

    def test_removal_preserves_other_consumer_state_and_proves_absence(self):
        self.reserve_ready()
        other = Target("another-project", "local-engine", self.root)
        sentinel = state.reserve(other, ENDPOINT)
        mocks = self.mock_runtime()
        mocks["clusters"].side_effect = [[self.target.name], []]
        lifecycle.down(self.target, self.target.name)
        self.assertFalse(self.target.path("owner.json").exists())
        self.assertEqual(state.load(other), sentinel)
        deleted = [call.args[1] for call in mocks["command"].call_args_list if "rm" in call.args[1]]
        self.assertEqual(len(deleted), 2)
        self.assertEqual({args[-1] for args in deleted}, {"a" * 64, "b" * 64})

    def test_interrupted_removal_finishes_without_repeating_destructive_command(self):
        record = self.reserve_ready()
        record["phase"] = "deleting"
        state.save(self.target, record)
        mocks = self.mock_runtime(existing=False)
        lifecycle.down(self.target, self.target.name)
        self.assertFalse(self.target.path("owner.json").exists())
        self.assertFalse(any("rm" in call.args[1] for call in mocks["command"].call_args_list))

    def test_failed_removal_preserves_state_for_retry(self):
        self.reserve_ready()
        mocks = self.mock_runtime()
        mocks["command"].side_effect = ValueError("safe dependency failure")
        with self.assertRaises(ValueError):
            lifecycle.down(self.target, self.target.name)
        self.assertEqual(state.load(self.target)["phase"], "deleting")

    def test_readiness_rejects_foreign_versions_labels_pressure_and_missing_capacity(self):
        runtime.check_readiness(self.target, ready(self.target))
        for change in [
            lambda node: node["metadata"]["labels"].update({LABEL: "foreign"}),
            lambda node: node["status"]["conditions"].pop(),
            lambda node: node["status"].update(allocatable={}),
            lambda node: node["status"]["nodeInfo"].update(kubeletVersion="v1.36.0"),
        ]:
            data = ready(self.target)
            change(data["items"][0])
            with self.assertRaises(ValueError):
                runtime.check_readiness(self.target, data)

    def test_runtime_rejects_remote_engine_and_small_capacity(self):
        with (
            patch.object(runtime, "command", return_value='"ssh://remote"'),
            self.assertRaises(ValueError),
        ):
            runtime.engine(self.target)
        with (
            patch.object(
                runtime,
                "command",
                side_effect=[
                    "kind v0.31.0",
                    json.dumps(ENDPOINT),
                    '{"os":"linux","architecture":"x86_64","cpus":2,"memory":1}',
                ],
            ),
            self.assertRaises(ValueError),
        ):
            runtime.prerequisites(self.target, creating=True)

    def test_explicit_context_discards_ambient_docker_and_kubernetes_redirects(self):
        with (
            patch.dict(
                os.environ,
                {
                    "DOCKER_HOST": "tcp://remote:2376",
                    "DOCKER_CONTEXT": "foreign",
                    "KUBECONFIG": "private",
                },
            ),
            patch("scripts.local_kind.subprocess.Popen") as popen,
            redirect_stdout(io.StringIO()),
        ):
            process = popen.return_value.__enter__.return_value
            process.returncode = 0
            process.communicate.return_value = (b"ok", b"")
            self.assertEqual(run(["kind", "version"], docker_context="local-engine"), "ok")
            environment = popen.call_args.kwargs["env"]
            self.assertEqual(environment["DOCKER_CONTEXT"], "local-engine")
            self.assertNotIn("DOCKER_HOST", environment)
            self.assertNotIn("KUBECONFIG", environment)

    def test_semantic_profile_identity_is_stable(self):
        self.assertEqual(
            identity(self.target), identity(Target("fleetiq", "local-engine", self.root))
        )

    def test_replacement_cluster_is_retained_and_never_deleted_by_name(self):
        self.reserve_ready()
        mocks = self.mock_runtime()
        with self.assertRaisesRegex(ValueError, "replacement"):
            lifecycle.down(self.target, self.target.name)
        removed = [
            call.args[1][-1] for call in mocks["command"].call_args_list if "rm" in call.args[1]
        ]
        self.assertEqual(set(removed), {"a" * 64, "b" * 64})
        self.assertEqual(state.load(self.target)["phase"], "deleting")

    def test_partial_deletion_resumes_only_a_remaining_verified_id_without_api(self):
        record = self.reserve_ready()
        record["phase"] = "deleting"
        state.save(self.target, record)
        mocks = self.mock_runtime(existing=False)

        def output(_target, args, **_kwargs):
            return "b" * 64 if "ps" in args and f"id={'b' * 64}" in args else ""

        mocks["command"].side_effect = output
        lifecycle.down(self.target, self.target.name)
        removed = [
            call.args[1][-1] for call in mocks["command"].call_args_list if "rm" in call.args[1]
        ]
        self.assertEqual(removed, ["b" * 64])
        mocks["incarnation"].assert_not_called()

    def test_archive_handoff_does_not_guess_a_parent_repository(self):
        with (
            patch.object(lifecycle, "profiles", replace(lifecycle.profiles, root=self.root)),
            patch.object(runtime, "command") as command,
        ):
            self.assertEqual(
                lifecycle.source_identity(self.target)["sourceBinding"], "caller-required"
            )
            command.assert_not_called()

    def test_container_boundary_rejects_foreign_and_replaced_node_identity(self):
        valid = list(nodes(self.target).values())
        names = "\n".join(nodes(self.target))
        with patch.object(
            runtime, "command", side_effect=[names, *[json.dumps(node) for node in valid]]
        ):
            self.assertEqual(runtime.node_identity(self.target), nodes(self.target))
        for field, value in [
            ("id", "invalid"),
            ("cluster", "perfeng-local"),
            ("image", "kindest/node:latest"),
            ("role", "foreign"),
        ]:
            changed = copy.deepcopy(valid)
            changed[0][field] = value
            with (
                patch.object(runtime, "command", side_effect=[names, json.dumps(changed[0])]),
                self.assertRaises(ValueError),
            ):
                runtime.node_identity(self.target)

    def test_container_limits_and_worker_taints_are_enforced(self):
        for field in ("memory", "cpu", "pids"):
            changed = nodes(self.target)
            changed[f"{self.target.name}-worker"][field] = 0
            with self.assertRaises(ValueError):
                runtime.verify_nodes(changed)
        data = ready(self.target)
        data["items"][1]["spec"] = {"taints": [{"key": "foreign", "effect": "NoSchedule"}]}
        with self.assertRaises(ValueError):
            runtime.check_readiness(self.target, data)


if __name__ == "__main__":
    unittest.main()
