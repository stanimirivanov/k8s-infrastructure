"""Protect time for native diagnostics after hosted setup."""

import os
import sys
import tomllib
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

import yaml

from harness import checks
from harness.manifest import WATCHDOG_SECONDS
from harness.tests.checkout import HarnessCheckout


class HostedBudgetTests(HarnessCheckout):
    def test_setup_cannot_consume_the_watchdog_and_reporting_window(self):
        for workflow, job in (
            ("kind-plan", "offline-plan"),
            ("validate", "supply-chain"),
            ("validate", "workflows-asset"),
        ):
            with self.subTest(job=job):
                path = self.checkout / f".github/workflows/{workflow}.yml"
                source = path.read_text()
                document = yaml.safe_load(source)
                document["jobs"][job]["steps"][0]["timeout-minutes"] = 30
                path.write_text(yaml.safe_dump(document))
                result = self.harness("check", "script-sprawl")
                path.write_text(source)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"{job}: timeout-minutes", result.stderr)
                self.assertIn("diagnostics", result.stderr)

    def test_short_job_early_step_cancellation_and_unbounded_setup(self):
        path = self.checkout / ".github/workflows/validate.yml"
        document = yaml.safe_load(path.read_text())
        audit = document["jobs"]["supply-chain"]
        audit["timeout-minutes"] -= 1
        audit["steps"][-1]["timeout-minutes"] = 11
        del document["jobs"]["workflows-asset"]["steps"][0]["timeout-minutes"]
        path.write_text(yaml.safe_dump(document))
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("supply-chain: timeout-minutes for job", result.stderr)
        self.assertIn("supply-chain: timeout-minutes for check step", result.stderr)
        self.assertIn("workflows-asset: give each staging step", result.stderr)

    def test_slow_make_is_reaped_and_reports_bounded_partial_evidence(self):
        manifest = tomllib.loads((self.checkout / "harness/manifest.toml").read_text())
        make = self.checkout / "make"
        make.write_text(
            f"#!{sys.executable}\n"
            "import os, sys, time\n"
            "print(os.getpid(), flush=True)\n"
            "print('progress ' + 'x' * 100000, file=sys.stderr, flush=True)\n"
            "time.sleep(30)\n"
        )
        make.chmod(0o700)
        self.assertEqual(
            WATCHDOG_SECONDS, {"kind-plan": 300, "supply-chain": 600, "workflows-asset": 600}
        )
        for name in tuple(WATCHDOG_SECONDS):
            stdout, stderr = StringIO(), StringIO()
            with (
                self.subTest(check=name),
                patch.dict(os.environ, PATH=str(self.checkout)),
                patch.dict(WATCHDOG_SECONDS, {name: 1}),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                self.assertEqual(checks.run_check(self.checkout, manifest, name), 2)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(stdout.getvalue()), 0)
                output = stderr.getvalue()
                self.assertTrue(output.startswith("progress "))
                self.assertLess(len(output), 66_536)
                self.assertIn("[Native diagnostic output truncated.]", output)
                self.assertIn(f"{name}: Makefile: incomplete: make ", output)
                self.assertIn("timed out after 1s", output)
                self.assertIn(manifest["checks"][name]["remediation"], output)
