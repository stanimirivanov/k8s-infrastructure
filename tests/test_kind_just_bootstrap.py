"""Replay the installed registered bootstrap from outside the selected checkout."""

import json
import sys
from pathlib import Path

from tests import test_kind_just as fixture


class BootstrapTests(fixture.RegisteredKindFixture):
    def test_failed_diff_keeps_private_evidence_and_resumes_with_a_new_attempt(self):
        target, environment, candidate = self.prepare_target("fleet", "fleet-sandbox")
        _, plan = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("native", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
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

        def invoke():
            return self.command(
                *route,
                "bootstrap",
                "--provider",
                str(self.provider),
                target,
                str(environment),
                cwd=self.root,
            )

        # An installed copy must never supply a missing selected worker.
        worker = self.provider / "src/k8s_infrastructure_provider/registered/_bootstrap.py"
        withheld = worker.rename(self.root / worker.name)
        try:
            refused = invoke()
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("registered._bootstrap", refused.stderr)
            self.assertFalse((self.bin / "kubectl.renders").exists())
            self.assertFalse((self.bin / "kubectl.apply-manifest").exists())
        finally:
            withheld.rename(worker)

        failure = self.bin / "kubectl.diff-error"
        failure.touch()
        result = invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("server-side diff", result.stderr)
        (attempt,) = plan.parent.parent.glob("bootstrap.*")
        self.assertFalse((attempt / "bootstrapped.json").exists())
        self.assertNotIn("sensitive-output", result.stderr + result.stdout)
        for log in attempt.glob("*.log"):
            self.assertNotIn(b"sensitive-output", log.read_bytes())
        failure.unlink()
        retry = invoke()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        proof = Path(retry.stdout.strip())
        self.assertNotEqual(proof.parent, attempt)
        self.assertTrue(attempt.exists())
        self.assertEqual(json.loads(proof.read_bytes())["controllerRollouts"], 7)
        self.assertEqual((self.bin / "kubectl.renders").read_text().splitlines(), ["render"] * 2)

    def test_extra_remote_resource_is_rejected_before_render_or_apply(self):
        config = self.provider / fixture.BASELINE / "addons/argocd/kustomization.yaml"
        config.write_text(
            config.read_text().replace(
                "resources:", "resources:\n  - https://invalid.example/unreviewed"
            )
        )
        self.provider_revision = self.commit(self.provider)
        target, environment, candidate = self.prepare_target("fleet", "fleet-sandbox")
        _, plan = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("native", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        result = self.operation("native", "bootstrap", target, str(environment))
        self.assertIn("Unreviewed Argo CD", result.stderr)
        self.assertFalse((self.bin / "kubectl.renders").exists())
        self.assertFalse((self.bin / "kubectl.apply-manifest").exists())
