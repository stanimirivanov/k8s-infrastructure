"""Exercise the installed checkout selector and confirmed-only recovery."""

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch
from zipfile import ZipFile

if TYPE_CHECKING or not Path(sys.executable).with_name("k8s-infrastructure").is_file():
    from src.k8s_infrastructure_provider import registered
else:
    from k8s_infrastructure_provider import registered
from tests import test_kind_just as fixture


class InstalledCreateTests(fixture.RegisteredKindFixture):
    def test_installed_create_and_verify(self):
        target, environment, candidate = self.prepare_target("fleet", "fleet-sandbox")
        registration = self.register("native", target, environment, candidate)
        self.assertEqual(registration.returncode, 0, registration.stderr)

        command = Path(sys.executable).with_name("k8s-infrastructure")
        route = (
            [str(command)]
            if command.is_file()
            else [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('src.k8s_infrastructure_provider',run_name='__main__')",
                str(self.provider),
            ]
        )

        def invoke(action, *args):
            return self.command(
                *route,
                action,
                "--provider",
                str(self.provider),
                target,
                *args,
                cwd=self.root,
            )

        result = invoke("plan", str(environment))
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = Path(result.stdout.strip()).with_name("saved.tfplan")
        approval = (
            hashlib.sha256(plan.read_bytes()).hexdigest(),
            "Operator",
            "2026-03-01T10:11:12Z",
        )
        refused = invoke("verify", str(plan))
        self.assertIn("no confirmed apply", refused.stderr)
        for name in ("binding.json", "main.tf", ".terraform.lock.hcl"):
            staged = plan.with_name(name)
            original = staged.read_bytes()
            staged.write_bytes(original + b" ")
            self.assertNotEqual(invoke("apply", str(plan), *approval).returncode, 0)
            staged.write_bytes(original)
        marker = self.bin / "tofu.graph-state"
        marker.write_text(str(self.root / "wrong-state"))
        self.assertIn("backend differs", invoke("apply", str(plan), *approval).stderr)
        marker.unlink()
        self.assertFalse(plan.with_name("apply-attempted.json").exists())
        repeat = self.bin / "tofu.repeat-exit"
        repeat.write_text("2")
        result = invoke("apply", str(plan), *approval)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("fixture repeat plan", plan.with_name("repeat.log").read_text())
        repeat.unlink()
        state = candidate.parent / "cluster.tfstate"
        original = state.read_bytes()
        state.write_bytes(original + b" ")
        self.assertIn("state changed", invoke("verify", str(plan)).stderr)
        state.write_bytes(original)
        changed = self.bin / "kubectl.uid"
        changed.write_text("wrong")
        self.assertIn("UID differs", invoke("verify", str(plan)).stderr)
        changed.unlink()
        self.assertIn("zero changes", invoke("verify", str(plan)).stdout)
        self.assertEqual((self.bin / "tofu.applies").read_text().splitlines(), [str(plan)])


class CreateTests(fixture.RegisteredKindFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.target, self.checkout, self.candidate = self.prepare_target("fleet", "fleet-sandbox")

    def prepare(self, **changes):
        path = self.checkout / "targets/sandbox.json"
        if changes:
            self.write_json(path, json.loads(path.read_bytes()) | changes)
            self.commit(self.checkout)
        registered.register(self.provider, self.target, self.checkout, self.candidate)
        review = registered.create_plan(self.provider, self.target, self.checkout)
        self.file = review.with_name("saved.tfplan")
        self.authorization = (
            hashlib.sha256(self.file.read_bytes()).hexdigest(),
            "Fixture",
            "2026-03-01T10:11:12Z",
        )

    def run_saved(self, authorization=None):
        return registered.saved_operation(self.provider, self.target, str(self.file), authorization)

    def test_confirmed_resume_checks_state_identity_and_readiness(self):
        self.prepare()
        marker = self.bin / "tofu.repeat-exit"
        marker.write_text("2")
        with self.assertRaisesRegex(registered.Refusal, "Repeat plan exited 2"):
            self.run_saved(self.authorization)
        marker.unlink()
        state = self.candidate.parent / "cluster.tfstate"
        original = state.read_bytes()
        state.write_bytes(original + b" ")
        with self.assertRaisesRegex(registered.Refusal, "state changed"):
            self.run_saved()
        state.write_bytes(original)
        uid = self.bin / "kubectl.uid"
        uid.write_text("drift")
        with self.assertRaisesRegex(registered.Refusal, "UID differs"):
            self.run_saved()
        uid.unlink()
        self.assertIn("zero changes", self.run_saved())
        self.assertIn("zero changes", self.run_saved())
        self.assertEqual((self.bin / "tofu.applies").read_text().splitlines(), [str(self.file)])

    def test_no_attempt_after_drift_or_invalid_approval(self):
        self.prepare()
        sha, name, time = self.authorization
        for approval, message in (
            ((sha, name, "2026-02-30T00:00:00Z"), "UTC"),
            ((sha, " ", time), "approver"),
            (("0" * 64, name, time), "SHA-256"),
        ):
            with self.assertRaisesRegex(registered.Refusal, message):
                self.run_saved(approval)
        for marker, message in (
            ("graph-missing", "backend differs"),
            ("graph-stale", "stale plan"),
            ("format", "show format"),
            ("version", "1.13.10"),
            ("show-public-api", "show format"),
        ):
            path = self.bin / ("tofu." + marker)
            path.touch()
            with self.assertRaisesRegex(registered.Refusal, message):
                self.run_saved(self.authorization)
            path.unlink()
        extra = self.file.with_name("override.tf")
        extra.touch()
        with self.assertRaisesRegex(registered.Refusal, "Unexpected configuration"):
            self.run_saved(self.authorization)
        self.assertFalse(self.file.with_name("apply-attempted.json").exists())

    def test_private_archive_checks_survive_matching_approvals(self):
        self.prepare()
        with ZipFile(self.file) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        for name, reason in (
            ("other", "unexpected"),
            ("tfconfig/modules.json", "single root"),
            ("tfconfig/m-/main.tf", "embedded module"),
            (".terraform.lock.hcl", "embedded dependency lock"),
        ):
            with ZipFile(self.file, "w") as archive:
                for key, value in (members | {name: b"[]"}).items():
                    archive.writestr(key, value)
            sha = hashlib.sha256(self.file.read_bytes()).hexdigest()
            self.file.with_name("SHA256SUMS").write_text(sha + "  saved.tfplan\n")
            with self.assertRaisesRegex(registered.Refusal, reason):
                self.run_saved((sha, *self.authorization[1:]))
        self.assertFalse(self.file.with_name("apply-attempted.json").exists())

    def test_ambiguous_apply_never_replays(self):
        self.prepare()
        (self.bin / "tofu.apply-error").touch()
        with self.assertRaisesRegex(registered.Refusal, "explicit Operations recovery"):
            self.run_saved(self.authorization)
        with self.assertRaisesRegex(registered.Refusal, "no confirmed apply"):
            self.run_saved()
        with self.assertRaisesRegex(registered.Refusal, "already attempted"):
            self.run_saved(self.authorization)

    def test_audited_checkout_defers_readiness_and_preserves_database_selection(self):
        self.prepare(
            profile="kind-perfeng-checkout",
            clusterName="fleet-disposable",
            httpsPort=18455,
            metadataAudit=True,
            databaseCapability=True,
        )
        self.assertIn("bootstrap", self.run_saved(self.authorization))
        self.assertTrue(self.file.with_name("database-capability.json").is_file())
        self.assertFalse(self.file.with_name("verified.json").exists())
        self.assertFalse(self.file.with_name("repeat.log").exists())
        self.assertFalse((self.file.parent.parent / "active-apply.json").exists())

    def test_checkout_refuses_changed_labels_mounts_and_audit_mode(self):
        self.prepare(
            profile="kind-perfeng-checkout",
            clusterName="fleet-disposable",
            httpsPort=18455,
            metadataAudit=True,
        )
        for before, after in (
            ("performance-generator", "other"),
            ("blocking-strict", "batch"),
            ("extra_port_mappings: [", "extra_mounts:[{}],extra_port_mappings: ["),
        ):
            self.assertIn(before, fixture.REGISTERED_TOFU)
            self.write_tool("tofu", fixture.REGISTERED_TOFU.replace(before, after))
            with self.assertRaisesRegex(registered.Refusal, "show format"):
                self.run_saved(self.authorization)
        self.assertFalse(self.file.with_name("apply-attempted.json").exists())

    def test_recovery_rechecks_audit_after_confirmed_apply(self):
        self.prepare(
            profile="kind-recovery-qualification",
            consumer="qual-recovery",
            httpsPort=18453,
            audit={
                "namespace": "rehearsal",
                "jobCreatorNamespace": "witness",
                "metadataUsers": ["system:serviceaccount:rehearsal:neutral-reader"],
            },
        )
        self.assertIn("bootstrap", self.run_saved(self.authorization))
        (mounted,) = self.file.parent.parent.glob("audit-policy.*.json")
        self.assertIn("zero changes", self.run_saved())
        mounted.write_text("{}")
        with self.assertRaisesRegex(registered.Refusal, "audit policy differs"):
            self.run_saved()

    def test_interrupted_worker_terminates_native_group_and_leaves_attempt_pending(self):
        self.prepare()
        self.write_tool(
            "tofu",
            fixture.REGISTERED_TOFU.replace(
                '    if [[ -f "$0.apply-error" ]]',
                '    echo "$$" > "$0.waiting"\n    exec /bin/sleep 60\n    if [[ -f "$0.apply-error" ]]',
            ),
        )
        installed = Path(sys.executable).with_name("k8s-infrastructure")
        route = (
            [str(installed), "apply", "--provider", str(self.provider)]
            if installed.is_file()
            else ["bash", str(self.provider / fixture.REGISTERED_LAUNCHER), "apply"]
        )
        command = [
            *route,
            self.target,
            str(self.file),
            *self.authorization,
        ]
        with subprocess.Popen(
            command, env=self.env, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        ) as worker:
            try:
                marker = self.bin / "tofu.waiting"
                deadline = time.monotonic() + 10
                while not marker.exists() and worker.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(marker.exists())
                self.assertNotEqual(
                    self.command(
                        "flock", "-n", str(self.candidate.parent / "operation.lock"), "true"
                    ).returncode,
                    0,
                )
                worker.terminate()
                stdout, stderr = worker.communicate(timeout=10)
                self.assertEqual(worker.returncode, 143, stderr)
                self.assertEqual(stdout, b"")
                self.assertIn(b"Private evidence", stderr)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(marker.read_text()), 0)
            finally:
                if worker.poll() is None:
                    worker.kill()
        self.assertTrue((self.file.parent.parent / "active-apply.json").is_file())
        self.assertFalse(self.file.with_name("applied.json").exists())
        with self.assertRaisesRegex(registered.Refusal, "no confirmed apply"):
            self.run_saved()
