"""Public provider behavior against the selected declarative checkout."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from scripts import local_kind
from scripts.providers.local_kind.capacity import policy
from scripts.providers.local_kind.minimal_demo import foundation
from src.k8s_infrastructure_provider import isolated


class ProviderTests(unittest.TestCase):
    def test_selected_profile_is_offline_and_pinned(self):
        run = Mock(side_effect=AssertionError("unexpected command"))
        profiles = isolated.Profiles(
            local_kind.ROOT, local_kind.NODE_IMAGE, policy, foundation.kubeadm_configuration
        )
        runtime = isolated.Runtime(profiles, run)
        provider = isolated.Provider(
            isolated.Lifecycle(profiles, runtime, isolated.State(profiles, run), run, run, run)
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for consumer in ("first", "second"):
                target = isolated.Target(consumer, "local-engine", root)
                self.assertEqual(
                    profiles.identity(target)["profileDigest"],
                    "sha256:6fbed03f2057aac02c6450d30827b792db63bdd20630c61d32d279e3027e9e8e",
                )
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(
                        provider.main(
                            [
                                "ensure",
                                "--profile",
                                target.profile,
                                "--consumer",
                                consumer,
                                "--docker-context",
                                target.docker_context,
                                "--state-root",
                                directory,
                            ]
                        ),
                        0,
                    )
                data = json.loads(output.getvalue())
                self.assertEqual(data["cluster"], consumer + "-local")
                self.assertEqual(data["execution"], "not-performed")
            self.assertEqual(list(root.iterdir()), [])
        run.assert_not_called()

    def test_inconsistent_profile_sources_are_rejected_before_io(self):
        run = Mock(side_effect=AssertionError("unexpected command"))
        profiles = isolated.Profiles(
            local_kind.ROOT, local_kind.NODE_IMAGE, policy, foundation.kubeadm_configuration
        )
        other = isolated.Profiles(Path("/foreign"), profiles.image, policy, profiles.kubeadm)
        runtime = isolated.Runtime(profiles, run)
        with self.assertRaisesRegex(ValueError, "profile source"):
            isolated.Lifecycle(profiles, runtime, isolated.State(other, run), run, run, run)
        run.assert_not_called()

    def test_private_reader_enforces_byte_limit_even_if_file_grows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owner"
            for size in (3, 4):
                path.write_bytes(b"a" * size)
                self.assertEqual(isolated.compat.read_bounded(path, 4), "a" * size)
            with patch.object(Path, "open", return_value=io.BytesIO(b"abcde")):
                with self.assertRaisesRegex(ValueError, "bounded ordinary"):
                    isolated.compat.read_bounded(path, 4)
            path.write_bytes(b"abcde")
            with self.assertRaisesRegex(ValueError, "bounded ordinary"):
                isolated.compat.read_bounded(path, 4)

    def test_registered_incarnation_uses_the_legacy_command_boundary(self):
        from scripts import consumer_runtime
        from scripts.providers.local_kind.profile import RegisteredKindTarget

        target = RegisteredKindTarget("sample", "reviewed", kubeconfig=Path("/fixture/config"))
        uid = "b0d8f12d-42ad-4eea-9303-ffaba205b01b"
        with (
            patch.object(consumer_runtime, "command", return_value=uid) as command,
            patch.object(consumer_runtime, "run", side_effect=AssertionError("unexpected process")),
        ):
            self.assertEqual(consumer_runtime.incarnation(target), uid)
        command.assert_called_once_with(
            target,
            [
                "kubectl",
                "--kubeconfig",
                "/fixture/config",
                "--context",
                "kind-reviewed",
                "get",
                "namespace",
                "kube-system",
                "-o",
                "jsonpath={.metadata.uid}",
            ],
            input_data=None,
        )

    def test_bounded_commands_preserve_explicit_context_and_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            target = isolated.Target("sample", "local-engine", Path(directory))
            run = Mock(return_value="kind v0.31.0")
            commands = isolated.Commands(run, local_kind.CommandFailure, 600)
            with isolated.compat.deadline(60):
                self.assertEqual(commands.command(target, ["kind", "version"]), "kind v0.31.0")
            self.assertEqual(run.call_args.kwargs["docker_context"], "local-engine")
            self.assertTrue(0 < run.call_args.kwargs["timeout"] <= 60)

    def test_registered_command_forwards_lock_only_inside_operation(self):
        target = isolated.RegisteredKindTarget("sample", "reviewed")
        run = Mock(return_value="observed")
        commands = isolated.Commands(run, local_kind.CommandFailure, 600)
        cancelled = Event()
        with tempfile.TemporaryFile() as lock:
            with isolated.compat.registered_operation(lock.fileno(), cancelled):
                commands.command(target, ["kubectl", "version"])
                self.assertEqual(run.call_args.kwargs["hold_lock"], lock.fileno())
                self.assertIs(run.call_args.kwargs["cancelled"], cancelled)
                self.assertIsNone(run.call_args.kwargs["docker_context"])
            commands.command(target, ["kubectl", "version"])
            self.assertNotIn("hold_lock", run.call_args.kwargs)
            self.assertNotIn("cancelled", run.call_args.kwargs)
        with self.assertRaisesRegex(ValueError, "lock descriptor is unavailable"):
            with isolated.compat.registered_operation(-1, cancelled):
                self.fail("invalid lock accepted")

    def test_execute_never_adopts_an_existing_name_or_prints_private_state(self):
        with tempfile.TemporaryDirectory() as directory:
            profiles = isolated.Profiles(
                local_kind.ROOT, local_kind.NODE_IMAGE, policy, foundation.kubeadm_configuration
            )
            target = isolated.Target("sample", "local-engine", Path(directory))
            external = Mock(side_effect=AssertionError("unexpected external operation"))
            runtime = isolated.Runtime(profiles, external)
            state = isolated.State(profiles, Mock(return_value=None))
            provider = isolated.Provider(
                isolated.Lifecycle(profiles, runtime, state, external, external, external)
            )
            args = [
                "--profile",
                target.profile,
                "--consumer",
                target.consumer,
                "--docker-context",
                target.docker_context,
                "--state-root",
                directory,
                "--execute",
            ]
            with (
                patch.object(runtime, "prerequisites", return_value="unix:///fixture"),
                patch.object(runtime, "tools", return_value={}),
                patch.object(runtime, "clusters", return_value=[target.name]),
            ):
                for action, reason in (
                    ("ensure", "Incomplete or foreign consumer identity; refusing adoption/repair"),
                    ("up", "Named consumer cluster already exists; refusing adoption"),
                ):
                    with self.subTest(action=action), redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(provider.main([action, *args]), 1)
                        self.assertEqual(output.getvalue(), f"Consumer lifecycle: {reason}\n")
                        self.assertFalse(target.directory.exists())
            target.directory.mkdir(mode=0o700)
            owner = target.path("owner.json")
            owner.touch(mode=0o600)
            owner.write_text("invalid private fixture")
            for action in ("health", "handoff"):
                with self.subTest(action=action), redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(provider.main([action, *args]), 1)
                    self.assertEqual(
                        output.getvalue(),
                        "Consumer lifecycle: Invalid ownership JSON; inspect the original private owner and configuration\n",
                    )
                    self.assertEqual(owner.read_text(), "invalid private fixture")
            external.assert_not_called()


class OwnerTests(unittest.TestCase):
    def test_only_unambiguous_owner_bytes_reach_configuration(self):
        raw = (
            b'{"profile":"fixture","nonce":"00000000-0000-4000-8000-000000000001",'
            b'"endpoint":"fixture","phase":"ready","nodeIds":{"node":"a"},"incarnation":null}'
        )
        read = Mock()
        files = isolated.OwnerFiles(Path, read, {"profile": "fixture"}, {"kind": "fixture"})
        read.side_effect = [raw, b"kind: fixture"]
        self.assertEqual(files.load()["phase"], "ready")
        for data in (
            raw.replace(b'"phase"', b'"phase":"partial","phase"'),
            raw.replace(b'"phase"', b'"phase":"ready","phase"'),
            raw.replace(b'"node"', rb'"\u006eode":"b","node"'),
            raw.replace(b'"incarnation"', b'"incarnation":"private-marker","incarnation"'),
            b'{"private-marker":',
            b"\xff",
            b"[" * 2000 + b"]" * 2000,
        ):
            read.reset_mock()
            read.side_effect = [data, b"kind: fixture"]
            with self.assertRaisesRegex(ValueError, "inspect the original private owner"):
                files.load()
            read.assert_called_once_with(Path("owner.json"), 16384)
