"""Exercise baseline DNS and PVC qualification through both registered launchers."""

import json
import shutil
import unittest
from pathlib import Path

from tests import test_kind_just as kind_fixture


@unittest.skipUnless(kind_fixture.JUST, "set KIND_TEST_JUST to the pinned Linux AMD64 just binary")
class RegisteredBaselineQualificationTests(kind_fixture.RegisteredKindFixture):
    def test_baseline_qualification_checks_the_create_receipt_through_both_interfaces(self):
        for name in (
            ".python-version",
            "pyproject.toml",
            "uv.lock",
            "clusters/local-kind/iac-pilot/rehearsal/probes.yaml",
        ):
            destination = self.provider / name
            destination.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(kind_fixture.REPO / name, destination)
        shutil.copytree(
            kind_fixture.REPO / "scripts",
            self.provider / "scripts",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        shutil.copytree(
            kind_fixture.REPO / "src",
            self.provider / "src",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"),
        )
        # Commit only the external-operation doubles into the disposable
        # fixture so the real launcher, main and receipt writer stay paired.
        driver = self.provider / "scripts/providers/local_kind/registered_qualification.py"
        with driver.open("a", encoding="utf-8") as fixture:
            fixture.write(
                """

runtime.incarnation = lambda target: target.expected_uid

def qualify_storage(target, *, fixture_created):
    assert Path(__file__).resolve().is_relative_to(Path.cwd())
    assert PROBES.is_file()
    return {"fixture": "staged-storage"}
"""
            )
        self.provider_revision = self.commit(self.provider)
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registration, plan = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("native", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        verified = plan.parent / "verified.json"
        original = json.loads(verified.read_text())
        record = json.loads(registration.read_text())
        (self.bin / "uv.target-lock").symlink_to(record["lock"])
        self.write_tool(
            "uv",
            """#!/bin/bash
set -eu
[[ $1 == --no-config ]]
shift
if [[ $1 == sync ]]; then
  [[ "$*" == 'sync --check --locked --offline --no-install-project' ]]
  [[ -f clusters/local-kind/iac-pilot/rehearsal/probes.yaml ]]
  [[ -f scripts/providers/local_kind/registered_qualification.py ]]
  exit 0
fi
[[ "$1 $2 $3 $4" == 'run --locked --offline --no-sync' ]]
[[ ${10} == kind-baseline && ${12} == stargazer-sandbox && ${13} == stargazer/sandbox ]]
if flock -n "$0.target-lock" true; then exit 99; fi
shift 4
[[ $1 == "$UV_PROJECT_ENVIRONMENT/bin/python" ]]
"$@"
touch -- "$0.called"
""",
        )

        self.write_json(verified, original | {"repeatPlanExit": 2})
        stale = self.operation("native", "qualify-baseline", target, str(verified))
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("verification receipt differs", stale.stderr)
        self.assertFalse((self.bin / "uv.called").exists())
        self.write_json(verified, original)
        (self.bin / "kubectl.uid").write_text("replacement-uid\n")
        changed = self.operation("native", "qualify-baseline", target, str(verified))
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn("live kube-system UID differs", changed.stderr)
        self.assertFalse((self.bin / "uv.called").exists())
        (self.bin / "kubectl.uid").unlink()

        for interface, prefix in (("native", ()), ("just", ("kind",))):
            with self.subTest(interface=interface):
                result = self.operation(
                    interface, *prefix, "qualify-baseline", target, str(verified)
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                summary = Path(result.stdout.strip())
                self.assertEqual(summary.name, "baseline-qualification.json")
                self.assertEqual(summary.parent.parent, plan.parent)
                receipt = json.loads(summary.read_text())
                self.assertEqual(receipt["outcome"], "qualified")
                self.assertEqual(receipt["providerRevision"], self.provider_revision)
                self.assertEqual(receipt["profile"], "kind-baseline")
                self.assertEqual(
                    receipt["capabilities"], {"storage": {"fixture": "staged-storage"}}
                )
                self.assertTrue((self.bin / "uv.called").exists())

    def test_baseline_qualification_refuses_a_retained_declaration(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        declaration = environment / "targets/sandbox.json"
        self.write_json(declaration, json.loads(declaration.read_text()) | {"disposable": False})
        self.commit(environment)
        _, plan = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("native", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)

        result = self.operation(
            "native", "qualify-baseline", target, str(plan.parent / "verified.json")
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires a reviewed disposable", result.stderr)
        self.assertEqual(list(plan.parent.glob("probes.*")), [])
