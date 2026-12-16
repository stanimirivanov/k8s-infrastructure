"""Refuse incompatible saved plans before recording an execution attempt."""

import hashlib
import json
import unittest
from pathlib import Path
from zipfile import ZipFile

from tests import test_kind_just as fixture


def replace_approved_bytes(plan: Path, contents: bytes) -> None:
    """Exercise semantic checks with a matching approval and checksum record."""
    plan.write_bytes(contents)
    plan.with_name("SHA256SUMS").write_text(
        f"{hashlib.sha256(contents).hexdigest()}  saved.tfplan\n"
    )


@unittest.skipUnless(fixture.JUST, "set KIND_TEST_JUST to the pinned Linux AMD64 just binary")
class RegisteredPlanContractTests(fixture.RegisteredKindFixture):
    def setUp(self):
        super().setUp()
        self.target, self.environment, candidate = self.prepare_target("fleet", "fleet-sandbox")
        _, self.create = self.approved_plan("native", self.target, self.environment, candidate)

    def test_incompatible_cli_or_plan_format_stops_before_apply(self):
        for marker, message in (
            ("version", "OpenTofu 1.13.10"),
            ("format", "show format 1.2"),
            ("graph-missing", "backend differs"),
        ):
            with self.subTest(marker=marker):
                override = self.bin / f"tofu.{marker}"
                override.touch()
                result = self.apply("just", self.target, self.create)
                override.unlink()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertNotIn("sensitive-sentinel", result.stderr + result.stdout)
                self.assertFalse(self.create.with_name("apply-attempted.json").exists())
                self.assertFalse((self.bin / "tofu.applies").exists())

    def test_wrong_embedded_lock_fails_even_with_matching_approval(self):
        altered = self.root / "wrong-lock.zip"
        with ZipFile(self.create) as original, ZipFile(altered, "w") as replacement:
            for name in original.namelist():
                data = original.read(name)
                if name == ".terraform.lock.hcl":
                    data += b"# changed bytes\n"
                replacement.writestr(name, data)
        replace_approved_bytes(self.create, altered.read_bytes())
        result = self.apply("native", self.target, self.create)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("embedded dependency lock differs", result.stderr)
        self.assertFalse((self.bin / "tofu.applies").exists())

    def test_destroy_refuses_plaintext_and_unreviewed_envelope(self):
        applied = self.apply("native", self.target, self.create)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        planned = self.operation("just", "plan-destroy", self.target, str(self.environment))
        self.assertEqual(planned.returncode, 0, planned.stderr)
        plan = Path(planned.stdout.strip()).with_name("saved.tfplan")
        version = self.bin / "tofu.version"
        version.touch()
        stopped = self.destroy("native", self.target, plan)
        version.unlink()
        self.assertNotEqual(stopped.returncode, 0)
        self.assertIn("OpenTofu 1.13.10", stopped.stderr)
        self.assertFalse(plan.with_name("destroy-attempted.json").exists())
        envelope = json.loads(plan.read_bytes())
        for contents in (
            self.create.read_bytes(),
            json.dumps(envelope | {"additional": "sensitive-sentinel"}).encode(),
        ):
            replace_approved_bytes(plan, contents)
            result = self.destroy("native", self.target, plan)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("encrypted OpenTofu plan", result.stderr)
            self.assertNotIn("sensitive-sentinel", result.stdout + result.stderr)
            self.assertFalse(plan.with_name("destroy-attempted.json").exists())
            self.assertFalse((self.bin / "tofu.destroy-applies").exists())
