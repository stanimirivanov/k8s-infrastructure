import io
import json
import os
import select
import signal
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, suppress
from pathlib import Path
from unittest.mock import call, patch

import yaml

from scripts.local_kind import (
    ACTIONS,
    CONTEXT,
    NAME,
    NODE_IMAGE,
    PROFILE,
    check_nodes,
    commands,
    ensure,
    execute,
    load_profile,
    main,
    normalize_state_root,
    run,
    verify_context,
    verify_local_docker,
)
from scripts.providers.local_kind import perfeng
from src.k8s_infrastructure_provider.perfeng import Lifecycle
from src.k8s_infrastructure_provider.runtime import CommandRunner
from tests.fixtures.command_io import child as io_child

LOCAL_SOCKET = '"unix:///var/run/docker.sock"'


class ClusterTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"DOCKER_HOST": ""}))

    def test_pinned_imports_share_the_provider_lifecycle_and_failure_type(self):
        from scripts import local_kind
        from scripts.providers.local_kind import runtime
        from scripts.runtime import diagnostics

        self.assertIs(local_kind.execute, perfeng.execute)
        self.assertIsInstance(local_kind.execute.__self__, Lifecycle)
        self.assertIsInstance(local_kind.run, CommandRunner)
        self.assertIs(local_kind.run, perfeng.run)
        self.assertIs(local_kind.CommandFailure, perfeng.CommandFailure)
        self.assertIs(local_kind.CommandFailure, runtime.CommandFailure)
        self.assertIs(local_kind.CommandFailure, diagnostics.CommandFailure)

    def test_lifecycle_rejects_another_cluster_name(self):
        with self.assertRaisesRegex(ValueError, "compatibility identity"):
            Lifecycle(perfeng.ROOT, "another", NODE_IMAGE, run)

    def test_state_root_normalization_returns_the_canonical_ordinary_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            self.assertEqual(normalize_state_root(root), root.resolve(strict=True))

    def test_private_stdin_is_delivered_without_printing(self):
        captured = io.StringIO()
        with redirect_stdout(captured):
            output = run(
                [sys.executable, "-c", "import sys; print(len(sys.stdin.buffer.read()))"],
                input_data=b"private-password",
            )
        self.assertEqual(output.strip(), "16")
        self.assertNotIn("private-password", captured.getvalue())

    def test_private_stdin_survives_backpressure_and_progress_once(self):
        captured = io.StringIO()
        with patch.object(CommandRunner, "progress_interval", 0.03), redirect_stdout(captured):
            output = run(
                io_child(),
                input_data=b"private-" * 32768,
                isolated_environment={},
                timeout=5,
            )
        self.assertEqual(output, "x" * 131072 + "é")
        self.assertIn("Still running", captured.getvalue())
        self.assertNotIn("private-", captured.getvalue())

    def test_private_input_eof_and_early_close(self):
        for data, code in (
            (b"", "import sys; assert sys.stdin.buffer.read() == b''"),
            (b"x" * 262144, "import os; os.close(0)"),
        ):
            self.assertEqual(
                run([sys.executable, "-I", "-c", code], input_data=data, timeout=3), ""
            )

    def test_invalid_utf8_is_withheld(self):
        with self.assertRaisesRegex(ValueError, "invalid UTF-8") as caught:
            run([sys.executable, "-I", "-c", "import os; os.write(1,b'private-'+bytes([255]))"])
        self.assertNotIn("private-", str(caught.exception))

    def test_utf8_output_and_non_locale_stderr(self):
        captured = io.StringIO()
        with redirect_stdout(captured):
            output = run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import os; os.write(1, b'caf\\xc3\\xa9'); "
                        "os.write(2, b'private-progress-\\xe2\\x8f\\xb3\\x8f')"
                    ),
                ]
            )
        self.assertEqual(output, "caf\u00e9")
        self.assertIn("Starting", captured.getvalue())
        self.assertIn("Completed", captured.getvalue())
        self.assertNotIn("private-progress", captured.getvalue())

    def test_failure_withholds_output_and_completion(self):
        captured = io.StringIO()
        with redirect_stdout(captured), self.assertRaisesRegex(ValueError, "exit 7") as caught:
            run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import os; os.write(1, b'private-output'); "
                        "os.write(2, b'private-error'); raise SystemExit(7)"
                    ),
                ]
            )
        from scripts.bootstrap_failure import evidence

        self.assertEqual(evidence(caught.exception, "capacity")["exitCode"], 7)
        self.assertNotIn("private-", captured.getvalue())
        self.assertNotIn("Completed", captured.getvalue())

    def test_command_timeout_terminates_the_process(self):
        with (
            patch.object(CommandRunner, "progress_interval", 0.1),
            redirect_stdout(io.StringIO()) as progress,
            self.assertRaisesRegex(ValueError, "timed out after 1s"),
        ):
            run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    "import os,time; os.close(1); os.close(2); time.sleep(5)",
                ],
                timeout=1,
            )
        self.assertIn("Still running", progress.getvalue())
        self.assertNotIn("Completed", progress.getvalue())

    @unittest.skipUnless(sys.platform == "linux", "native Linux process group boundary")
    def test_caller_interruption_terminates_the_owned_process_group(self):
        fixture = """
import os
import signal
import sys
import time
from pathlib import Path
sys.stdin.buffer.read(1)
child = os.fork()
if not child:
    time.sleep(5)
    sys.exit(0)
Path(sys.argv[1]).write_text(f"{os.getpid()} {child}")
os.kill(os.getppid(), signal.SIGUSR1)
time.sleep(0.2)
"""
        for interruption in (TimeoutError, KeyboardInterrupt):
            with (
                self.subTest(interruption=interruption),
                tempfile.TemporaryDirectory() as directory,
            ):
                ready = Path(directory) / "ready"

                def interrupted(_number, _frame, error=interruption):
                    raise error

                previous = signal.signal(signal.SIGUSR1, interrupted)
                try:
                    with redirect_stdout(io.StringIO()), self.assertRaises(interruption):
                        run([sys.executable, "-c", fixture, str(ready)], input_data=b"x")
                    _, child = map(int, ready.read_text().split())
                    try:
                        descriptor = os.pidfd_open(child)
                    except ProcessLookupError:
                        continue
                    try:
                        self.assertTrue(select.select([descriptor], [], [], 1)[0])
                    finally:
                        os.close(descriptor)
                finally:
                    signal.signal(signal.SIGUSR1, previous)
                    if ready.exists():
                        leader, _ = map(int, ready.read_text().split())
                        with suppress(ProcessLookupError):
                            os.killpg(leader, signal.SIGKILL)

    def test_invalid_stdout_fails_without_false_completion(self):
        captured = io.StringIO()
        with redirect_stdout(captured), self.assertRaisesRegex(ValueError, "invalid UTF-8"):
            run([sys.executable, "-c", "import os; os.write(1, b'\\x8f')"])
        self.assertNotIn("Completed", captured.getvalue())

    def test_remote_docker_endpoints_rejected(self):
        with (
            patch.dict(os.environ, {"DOCKER_HOST": "tcp://remote:2376"}),
            patch.object(CommandRunner, "__call__") as run,
        ):
            with self.assertRaises(ValueError):
                verify_local_docker()
            run.assert_not_called()
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(CommandRunner, "__call__", return_value='"ssh://remote"'):
                with self.assertRaises(ValueError):
                    verify_local_docker()
            with patch.object(
                CommandRunner,
                "__call__",
                return_value='"unix:///var/run/docker.sock"',
            ):
                verify_local_docker()

    def test_failed_creation_is_retained_not_deleted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()

            def fake_run(command):
                if command == ["kind", "version"]:
                    return "kind v0.31.0"
                if command[:3] == ["docker", "context", "inspect"]:
                    return LOCAL_SOCKET
                if command == ["kind", "get", "clusters"]:
                    return ""
                if command[:3] == ["kind", "create", "cluster"]:
                    raise ValueError("creation failed")
                return ""

            with patch.object(CommandRunner, "__call__", side_effect=fake_run) as run:
                with self.assertRaises(ValueError):
                    execute("up", root)
                self.assertFalse(any("delete" in call.args[0] for call in run.call_args_list))
            self.assertTrue((root / ".local/perfeng-local.kubeconfig").exists())

    def test_confirmed_teardown_only_removes_dedicated_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / ".local").mkdir()
            config = root / ".local/perfeng-local.kubeconfig"
            config.write_text("clusters: [{name: local}]")
            sentinel = root / "keep.txt"
            sentinel.write_text("keep")
            with (
                patch.object(Lifecycle, "verify_context") as verify,
                patch.object(
                    CommandRunner,
                    "__call__",
                    side_effect=["kind v0.31.0", LOCAL_SOCKET, NAME, ""],
                ) as run,
            ):
                with patch("builtins.print"):
                    execute("down", root, NAME)
                verify.assert_called_once_with(root)
                self.assertEqual(run.call_args.args[0], commands("down", root)[0])
            self.assertFalse(config.exists())
            self.assertEqual(sentinel.read_text(), "keep")

    def test_commands_always_pin_context_and_kubeconfig(self):
        for action in ["up", "health", "down"]:
            for command in commands(action):
                self.assertIn("--kubeconfig", command)
                if command[0] == "kubectl":
                    self.assertEqual(command[command.index("--context") + 1], CONTEXT)
                self.assertNotEqual(command[0], "helm")
        self.assertFalse(any("delete" in command for command in commands("up")))

    def test_down_requires_confirmation_before_any_command(self):
        with patch.object(CommandRunner, "__call__") as run:
            with self.assertRaises(ValueError):
                execute("down")
            run.assert_not_called()

    def test_unknown_execution_action_fails_before_any_command(self):
        with patch.object(CommandRunner, "__call__") as run:
            with self.assertRaisesRegex(ValueError, "Unknown executable"):
                execute("ensure")
            run.assert_not_called()

    def test_up_never_recreates_existing_cluster(self):
        with patch.object(
            CommandRunner, "__call__", side_effect=["kind v0.31.0", LOCAL_SOCKET, NAME]
        ) as run:
            with self.assertRaises(ValueError):
                execute("up")
            self.assertEqual(run.call_count, 3)

    def test_ensure_reuses_only_a_healthy_owned_cluster(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / ".local").mkdir()
            (root / ".local/perfeng-local.kubeconfig").write_text("owned")
            with (
                patch.object(CommandRunner, "__call__", side_effect=[LOCAL_SOCKET, NAME]),
                patch.object(Lifecycle, "execute") as execute,
            ):
                ensure(root)
            execute.assert_called_once_with("health", root)

    def test_ensure_creates_only_when_cluster_and_kubeconfig_are_absent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with (
                patch.object(CommandRunner, "__call__", side_effect=[LOCAL_SOCKET, ""]),
                patch.object(Lifecycle, "execute") as execute,
            ):
                ensure(root)
            self.assertEqual(execute.call_args_list, [call("up", root), call("health", root)])

    def test_ensure_rejects_incomplete_local_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / ".local").mkdir()
            config = root / ".local/perfeng-local.kubeconfig"
            config.write_text("orphaned")
            with patch.object(CommandRunner, "__call__", side_effect=[LOCAL_SOCKET, ""]):
                with self.assertRaisesRegex(ValueError, "without the named local cluster"):
                    ensure(root)
            config.unlink()
            with patch.object(CommandRunner, "__call__", side_effect=[LOCAL_SOCKET, NAME]):
                with self.assertRaisesRegex(ValueError, "without its dedicated kubeconfig"):
                    ensure(root)

    def test_wrong_kind_version_is_rejected(self):
        with patch.object(CommandRunner, "__call__", return_value="kind v0.30.0") as run:
            with self.assertRaises(ValueError):
                execute("up")
            self.assertEqual(run.call_count, 1)

    def test_foreign_kubeconfig_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / ".local").mkdir()
            config = root / ".local/perfeng-local.kubeconfig"
            config.write_text("clusters: [{name: production}]")
            with patch.object(CommandRunner, "__call__", return_value="clusters: [{name: local}]"):
                with self.assertRaises(ValueError):
                    verify_context(root)

    def test_matching_kubeconfig_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / ".local").mkdir()
            config = root / ".local/perfeng-local.kubeconfig"
            value = {"clusters": [{"name": CONTEXT}], "users": [], "contexts": []}
            config.write_text(yaml.safe_dump(value))
            with patch.object(CommandRunner, "__call__", return_value=yaml.safe_dump(value)):
                verify_context(root)

    def test_node_readiness_and_pressure_fail_closed(self):
        healthy = {
            "items": [
                {
                    "metadata": {"labels": {"workload": role}},
                    "status": {
                        "conditions": [
                            {"type": "Ready", "status": "True"},
                            *[
                                {"type": kind, "status": "False"}
                                for kind in ["MemoryPressure", "DiskPressure", "PIDPressure"]
                            ],
                        ]
                    },
                }
                for role in ["control-plane", "performance-generator", "sut"]
            ]
        }
        check_nodes(healthy)
        for status in ["True", "Unknown"]:
            data = json.loads(json.dumps(healthy))
            data["items"][1]["status"]["conditions"][1]["status"] = status
            with self.assertRaises(ValueError):
                check_nodes(data)
        for data in [
            {"items": []},
            {"items": healthy["items"][:2]},
            {"items": [{"metadata": {}, "status": {}} for _ in range(3)]},
        ]:
            with self.assertRaises(ValueError):
                check_nodes(data)

    def test_preview_has_no_execution(self):
        with patch.object(CommandRunner, "__call__") as run:
            for action in ["up", "health", "down"]:
                self.assertTrue(commands(action))
            run.assert_not_called()

    def test_profile_preserves_reviewed_cluster_identity(self):
        profile = load_profile()

        self.assertEqual(PROFILE.parts[-3:], ("local-kind", "perfeng-local", "cluster-config.yaml"))
        self.assertEqual(profile["name"], NAME)
        self.assertEqual({node["image"] for node in profile["nodes"]}, {NODE_IMAGE})
        self.assertEqual(ACTIONS, ("up", "ensure", "health", "down"))

    def test_changed_profile_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cluster-config.yaml"
            profile = load_profile()
            profile["networking"]["apiServerAddress"] = "0.0.0.0"
            path.write_text(yaml.safe_dump(profile), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "compatibility identity"):
                load_profile(path)

    def test_live_cli_dispatches_the_selected_action_and_state_root(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(Lifecycle, "execute") as execute,
        ):
            self.assertEqual(main(["health", "--execute", "--state-root", directory]), 0)

        execute.assert_called_once_with("health", Path(directory).resolve(), None)

    def test_live_ensure_cli_uses_the_idempotent_entry_point(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(Lifecycle, "ensure") as ensure,
            patch.object(Lifecycle, "execute") as execute,
        ):
            self.assertEqual(main(["ensure", "--execute", "--state-root", directory]), 0)

        ensure.assert_called_once_with(Path(directory).resolve())
        execute.assert_not_called()

    def test_preview_cli_is_offline(self):
        captured = io.StringIO()
        with patch.object(CommandRunner, "__call__") as run, redirect_stdout(captured):
            self.assertEqual(main(["up"]), 0)

        run.assert_not_called()
        preview = captured.getvalue().splitlines()
        self.assertIn(str(PROFILE), json.loads(preview[0]))
        self.assertIn("Add --execute", captured.getvalue())

    def test_preview_accepts_explicit_consumer_state_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            captured = io.StringIO()
            with (
                patch.object(CommandRunner, "__call__") as run,
                redirect_stdout(captured),
            ):
                self.assertEqual(main(["health", "--state-root", str(root)]), 0)

        run.assert_not_called()
        command = json.loads(captured.getvalue().splitlines()[0])
        self.assertIn(str(root / ".local/perfeng-local.kubeconfig"), command)


if __name__ == "__main__":
    unittest.main()
