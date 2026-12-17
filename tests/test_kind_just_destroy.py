"""Prove encrypted destroy and confirmed retirement with disposable command fixtures."""

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from tests import test_kind_just as fixture

if TYPE_CHECKING or not Path(sys.executable).with_name("k8s-infrastructure").is_file():
    from src.k8s_infrastructure_provider import registered
else:
    from k8s_infrastructure_provider import registered


class DestroyTests(fixture.RegisteredKindFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.target, self.checkout, candidate = self.prepare_target("fleet", "fleet-sandbox")
        self.registration = registered.register(
            self.provider, self.target, self.checkout, candidate
        )
        self.state = candidate.with_name("cluster.tfstate")
        create = registered.create_plan(self.provider, self.target, self.checkout).with_name(
            "saved.tfplan"
        )
        registered.saved_operation(self.provider, self.target, str(create), self.approval(create))
        self.saved = registered.plan_destroy(self.provider, self.target, self.checkout).with_name(
            "saved.tfplan"
        )
        self.key = self.registrations / ".destroy-keys" / (self.target + ".key")
        self.approved = self.approval(self.saved)
        self.pending = self.saved.parent.parent / "active-destroy.json"
        self.executions = self.bin / "tofu.destroy-applies"

    @staticmethod
    def approval(file):
        return hashlib.sha256(file.read_bytes()).hexdigest(), "Reviewer", "2026-03-01T10:11:12Z"

    def execute(self, approval=None):
        return registered.destroy(
            self.provider, self.target, str(self.saved), approval or self.approved
        )

    def test_only_confirmed_retirement_can_resume(self):
        with (
            patch.object(Path, "rename", side_effect=OSError),
            self.assertRaisesRegex(registered.Refusal, "archive"),
        ):
            self.execute()
        self.assertTrue(self.registration.exists())
        self.assertTrue(self.pending.exists())
        with self.assertRaisesRegex(registered.Refusal, "approval"):
            self.execute((self.approved[0], "Someone else", self.approved[2]))
        retired = self.execute()
        self.assertEqual(retired, self.saved.with_name("retired-registration.json"))
        self.assertFalse(self.registration.exists())
        self.assertFalse(self.pending.exists())
        self.assertEqual(self.executions.read_text().splitlines(), [self.approved[0]])
        for path in self.saved.parent.iterdir():
            if path.is_file():
                self.assertNotIn(self.key.read_bytes().strip(), path.read_bytes())
                self.assertNotIn(b"sensitive-sentinel", path.read_bytes())

    def test_tampering_never_records_an_attempt(self):
        original = self.saved.read_bytes()
        for data in (
            b"plaintext",
            b"{}",
            b'{"meta":{},"meta":{}}',
            json.dumps(json.loads(original) | {"encrypted_data": "!"}).encode(),
            json.dumps(json.loads(original) | {"extra": 1}).encode(),
        ):
            self.saved.write_bytes(data)
            approved = self.approval(self.saved)
            self.saved.with_name("SHA256SUMS").write_text(approved[0] + "  saved.tfplan\n")
            with self.assertRaisesRegex(registered.Refusal, "encrypted OpenTofu plan"):
                self.execute(approved)
        self.saved.write_bytes(original)
        self.saved.with_name("SHA256SUMS").write_text(self.approved[0] + "  saved.tfplan\n")
        for path in (self.key, self.state, self.saved.with_name(".terraform.lock.hcl")):
            contents = path.read_bytes()
            path.write_bytes(contents + b" ")
            with self.assertRaises(registered.Refusal):
                self.execute()
            path.write_bytes(contents)
        key = self.key.read_bytes()
        self.key.write_bytes(b"1" * 64 + b"\n")
        with self.assertRaisesRegex(registered.Refusal, "expected bound"):
            self.execute()
        self.key.write_bytes(key)
        for marker, value in (
            ("docker.id", "wrong"),
            ("kubectl.uid", "other"),
            ("tofu.graph-state", "other"),
            ("tofu.graph-stale", ""),
        ):
            flag = self.bin / marker
            flag.write_text(value)
            with self.assertRaises(registered.Refusal):
                self.execute()
            flag.unlink()
        self.assertFalse(self.pending.exists())
        self.assertFalse(self.saved.with_name("destroy-attempted.json").exists())
        self.assertFalse(self.executions.exists())
        self.assertTrue(self.registration.is_file())

    def test_failed_apply_never_replays(self):
        (self.bin / "tofu.apply-error").touch()
        with self.assertRaisesRegex(registered.Refusal, "did not confirm"):
            self.execute()
        with self.assertRaisesRegex(registered.Refusal, "no confirmed destroy"):
            self.execute()
        self.assertTrue(self.registration.is_file())
        self.assertTrue(self.pending.is_file())
        self.assertEqual(self.executions.read_text().splitlines(), [self.approved[0]])

    def test_confirmed_but_nonempty_state_retains_reservation(self):
        self.write_tool(
            "tofu",
            fixture.REGISTERED_TOFU.replace(
                '"resources":[]', '"resources":[{"name":"unexpected"}]'
            ),
        )
        for _ in range(2):
            with self.assertRaisesRegex(registered.Refusal, "empty state"):
                self.execute()
        self.assertTrue(self.registration.exists())
        self.assertTrue(self.pending.exists())
        self.assertEqual(self.executions.read_text().splitlines(), [self.approved[0]])


class InterruptedDestroyTests(fixture.RegisteredKindFixture):
    def test_interruption_during_apply_blocks_replay(self):
        self.exercise("tofu", '    write_provider_config\n    if [[ -f "$0.apply-error" ]]')

    def test_interruption_during_retirement_resumes_proof_only(self):
        self.exercise("docker", '    if [[ -f "$0.containers" ]]')

    def exercise(self, tool, anchor):
        installed = Path(sys.executable).with_name("k8s-infrastructure")
        routes = {"native": ["bash", str(self.provider / fixture.REGISTERED_LAUNCHER)]}
        if installed.is_file():
            routes = {"installed": [str(installed)]}
        elif fixture.JUST:
            routes["recipe"] = [fixture.JUST]
        for name, route in routes.items():
            with self.subTest(route=name):
                target, environment, candidate = self.prepare_target(name, name + "-sandbox")
                registration, create = self.approved_plan("native", target, environment, candidate)
                applied = self.apply("native", target, create)
                self.assertEqual(applied.returncode, 0, applied.stderr)

                binding = (
                    ["--provider", str(self.provider), target] if name == "installed" else [target]
                )
                result = self.command(
                    *route, "plan-destroy", *binding, str(environment), cwd=self.provider
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                plan = Path(result.stdout.strip()).with_name("saved.tfplan")
                args = [*route, "destroy", *binding, str(plan), *DestroyTests.approval(plan)]
                self.interrupt(tool, anchor, args, candidate)
                self.assertTrue(registration.exists())
                self.assertTrue((plan.parent.parent / "active-destroy.json").exists())
                self.assertEqual(plan.with_name("destroy-applied.json").exists(), tool == "docker")
                retry = self.command(*args, cwd=self.provider)
                if tool == "docker":
                    self.assertEqual(retry.returncode, 0, retry.stderr)
                    self.assertFalse(registration.exists())
                else:
                    self.assertIn("no confirmed destroy", retry.stderr)
                    self.assertTrue(registration.exists())
                executions = self.bin / "tofu.destroy-applies"
                self.assertEqual(
                    executions.read_text().splitlines(), [DestroyTests.approval(plan)[0]]
                )
                executions.unlink()

    def interrupt(self, tool, anchor, args, candidate):
        import signal
        import subprocess
        import time

        script = (self.bin / tool).read_text()
        self.assertIn(anchor, script)
        marker = self.bin / (tool + ".waiting")
        self.write_tool(
            tool,
            script.replace(
                anchor, '    echo "$$ $PPID" > "$0.waiting"\n    exec /bin/sleep 30\n' + anchor
            ),
        )
        with subprocess.Popen(
            args,
            cwd=self.provider,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as process:
            try:
                deadline = time.monotonic() + 10
                while (
                    process.poll() is None and not marker.exists() and time.monotonic() < deadline
                ):
                    time.sleep(0.02)
                self.assertTrue(marker.exists())
                lock = str(candidate.with_name("operation.lock"))
                self.assertNotEqual(self.command("flock", "-n", lock, "true").returncode, 0)
                # Just can place the recipe in its own process group. Interrupt the
                # actual worker supervising this isolated command in every route.
                child, worker = map(int, marker.read_text().split())
                self.assertGreater(worker, 1)
                self.assertNotEqual(worker, os.getpid())
                os.kill(worker, signal.SIGTERM)
                _, errors = process.communicate(timeout=10)
                self.assertIn(b"Private evidence", errors)
                self.assertNotEqual(process.returncode, 0)
                self.assertEqual(self.command("flock", "-w", "5", lock, "true").returncode, 0)
                with self.assertRaises(ProcessLookupError):
                    os.kill(child, 0)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                self.write_tool(tool, script)
                marker.unlink(missing_ok=True)
