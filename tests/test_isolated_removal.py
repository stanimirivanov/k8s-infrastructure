"""Crash and resume confirmed isolated teardown using real private state files."""

import io
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import consumer_kind
from scripts.providers.local_kind.capacity import cli as capacity
from scripts.providers.local_kind.lifecycle import operations as lifecycle
from scripts.providers.local_kind.profile import Target
from scripts.providers.local_kind.runtime import operations as runtime
from scripts.providers.local_kind.state import operations as state
from tests.test_consumer_kind import ENDPOINT, UID, nodes

FILES = ("kubeconfig", "kind.yaml", "owner.json")


class RemovalTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.target = Target("sample", "local-engine", root)
        self.owner = self.target.path("owner.json")
        self.record = state.reserve(self.target, ENDPOINT)
        self.record.update(
            phase="deleting",
            incarnation=UID,
            nodeIds={name: node["id"] for name, node in nodes(self.target).items()},
        )
        state.save(self.target, self.record)
        self.endpoint = stack.enter_context(
            patch.object(runtime, "prerequisites", return_value=ENDPOINT)
        )
        self.clusters = stack.enter_context(patch.object(runtime, "clusters", return_value=[]))
        self.command = stack.enter_context(patch.object(runtime, "command", return_value=""))
        self.incarnation = stack.enter_context(
            patch.object(runtime, "incarnation", side_effect=AssertionError("API access"))
        )

    def cli(self):
        t = self.target
        with redirect_stdout(io.StringIO()) as output:
            result = consumer_kind.main(
                [
                    "down",
                    "--profile",
                    t.profile,
                    "--consumer",
                    t.consumer,
                    "--docker-context",
                    t.docker_context,
                    "--state-root",
                    str(t.state_root),
                    "--confirm-delete",
                    t.name,
                    "--execute",
                ]
            )
        return result, output.getvalue()

    def interrupt(self, suffix):
        stop = self.target.path(suffix)
        unlink = Path.unlink

        def interrupted(path, *args, **kwargs):
            unlink(path, *args, **kwargs)
            if path == stop:
                raise KeyboardInterrupt

        with patch.object(Path, "unlink", interrupted), self.assertRaises(KeyboardInterrupt):
            lifecycle.down(self.target, self.target.name)
        self.command.reset_mock()

    def check_resume(self, suffix):
        self.interrupt(suffix)
        code, output = self.cli()
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)["outcome"], "removed")
        self.assertFalse(any(self.target.path(name).exists() for name in FILES))
        self.assertFalse(any("rm" in c.args[1] for c in self.command.call_args_list))
        self.incarnation.assert_not_called()
        self.incarnation.side_effect = None
        self.incarnation.return_value = UID
        with (
            patch.object(runtime, "tools"),
            patch.object(runtime, "verify_context"),
            patch.object(runtime, "node_identity", return_value=nodes(self.target)),
            patch.object(runtime, "kubectl"),
            patch.object(capacity, "configure"),
            patch.object(lifecycle, "observe", return_value={"ready": True, "incarnation": UID}),
        ):
            self.assertEqual(lifecycle.ensure(self.target), {"ready": True, "incarnation": UID})
        fresh = state.load(self.target)
        self.assertNotEqual(fresh["nonce"], self.record["nonce"])
        self.assertEqual(fresh["phase"], "ready")

    def test_interrupted_after_configuration(self):
        self.check_resume("kind.yaml")

    def test_interrupted_after_credentials(self):
        self.check_resume("kubeconfig")

    def test_interrupted_after_owner(self):
        self.check_resume("owner.json")

    def refuse(self):
        before = self.owner.read_bytes()
        with self.assertRaises((ValueError, FileNotFoundError)):
            lifecycle.down(self.target, self.target.name)
        self.assertEqual(self.owner.read_bytes(), before)
        self.assertFalse(any("rm" in c.args[1] for c in self.command.call_args_list))
        self.incarnation.assert_not_called()

    def test_ambiguous_deletion_cannot_resume_at_any_cleanup_boundary(self):
        valid = self.owner.read_bytes()
        for suffix in (None, "kubeconfig", "kind.yaml"):
            if suffix:
                self.interrupt(suffix)
            self.endpoint.reset_mock()
            self.clusters.reset_mock()
            self.owner.write_bytes(valid.replace(b'"phase"', b'"phase":"ready","phase"'))
            before = {p: (p.stat().st_mode, p.read_bytes()) for p in self.owner.parent.iterdir()}
            code, output = self.cli()
            self.assertEqual(code, 1)
            self.assertIn("inspect", output)
            self.assertEqual(
                {p: (p.stat().st_mode, p.read_bytes()) for p in self.owner.parent.iterdir()}, before
            )
            self.endpoint.assert_not_called()
            self.command.assert_not_called()
            self.clusters.assert_not_called()
            self.owner.write_bytes(valid)

    def test_only_confirmed_deleting_owner_can_finish_without_configuration(self):
        self.interrupt("kind.yaml")
        with self.assertRaises(FileNotFoundError):
            state.load(self.target)
        with self.assertRaisesRegex(ValueError, "confirm-delete"):
            lifecycle.down(self.target, "another")
        for change in (
            *({"phase": phase} for phase in ("partial", "ready", "creating", "provisioned")),
            {"phase": []},
            {"nonce": "invalid"},
            {"incarnation": None},
            {"incarnation": "invalid"},
            {"nodeIds": {}},
            {"nodeIds": dict.fromkeys(self.record["nodeIds"], "a" * 64)},
            {"nodeIds": dict.fromkeys(self.record["nodeIds"], "short")},
            {"consumer": "other"},
        ):
            with self.subTest(change=change):
                self.owner.write_text(json.dumps(self.record | change))
                self.refuse()
        self.command.assert_not_called()

    def test_missing_configuration_out_of_order_or_modified_is_refused(self):
        config = self.target.path("kind.yaml")
        config.unlink()
        self.refuse()
        config.write_text("{}")
        self.refuse()
        self.command.assert_not_called()

    def test_recovery_rechecks_endpoint_and_every_container_selector(self):
        self.interrupt("kind.yaml")
        self.endpoint.return_value = "unix:///other"
        self.refuse()
        self.endpoint.return_value = ENDPOINT
        self.clusters.return_value = [self.target.name]
        self.refuse()
        self.clusters.return_value = []
        for selector in ("id=" + "a" * 64, "id=" + "b" * 64, "label=", "name="):
            with self.subTest(selector=selector):

                def query(target, args, selector=selector):
                    if any(arg.startswith(selector) for arg in args):
                        return selector[3:] if selector.startswith("id=") else "c" * 64
                    return ""

                self.command.side_effect = query
                self.refuse()

    def test_reappearing_credentials_are_retained(self):
        self.interrupt("kind.yaml")
        credentials = self.target.path("kubeconfig")

        def replace(target):
            credentials.write_text("replacement")
            return []

        self.clusters.side_effect = replace
        self.refuse()
        self.assertEqual(credentials.read_text(), "replacement")

    def test_absent_owner_never_authorizes_cleanup(self):
        self.interrupt("owner.json")
        self.clusters.return_value = [self.target.name]
        with self.assertRaisesRegex(ValueError, "replacement"):
            lifecycle.down(self.target, self.target.name)
        self.clusters.return_value = []
        config = self.target.path("kind.yaml")
        config.touch(mode=0o600)
        config.write_text("foreign")
        with self.assertRaisesRegex(ValueError, "foreign"):
            lifecycle.down(self.target, self.target.name)
        self.assertEqual(config.read_text(), "foreign")

    def test_owner_replacement_between_absence_check_and_unlink_is_retained(self):
        self.interrupt("kind.yaml")
        replacement = self.record | {"nonce": UID}

        def replace(target):
            self.owner.write_text(json.dumps(replacement))
            return []

        self.clusters.side_effect = replace
        with self.assertRaisesRegex(ValueError, "identity changed"):
            lifecycle.down(self.target, self.target.name)
        self.assertEqual(json.loads(self.owner.read_text()), replacement)

    def test_redirected_configuration_and_pending_transition_are_refused(self):
        self.interrupt("kind.yaml")
        config = self.target.path("kind.yaml")
        config.symlink_to(self.owner)
        self.refuse()
        config.unlink()
        self.target.path("transition.json").touch(mode=0o600)
        self.target.path("transition.json").write_text("{}")
        self.refuse()
        self.command.assert_not_called()
