"""Exercise the same registered checkout inputs used for saved plans."""

import hashlib
import json
from pathlib import Path

from tests.test_kind_just import RegisteredKindFixture


class CheckoutAuditTest(RegisteredKindFixture):
    def selected(self, enabled):
        owner = "audited" if enabled else "ordinary"
        target, environment, candidate = self.prepare_target(owner, owner + "-disposable")
        declaration = environment / "targets/sandbox.json"
        value = json.loads(declaration.read_bytes()) | {
            "profile": "kind-perfeng-checkout",
            "httpsPort": 18459 if enabled else 18458,
        }
        if enabled:
            value["metadataAudit"] = True
        self.write_json(declaration, value)
        self.commit(environment)
        result = self.register("native", target, environment, candidate)
        self.assertEqual(result.returncode, 0, result.stderr)
        registration = json.loads((self.registrations / f"{target}.json").read_bytes())
        run = self.plan("native", target, environment)
        self.assertEqual(run.returncode, 0, run.stderr)
        folder = Path(run.stdout.strip()).parent
        policy = folder / "audit-policy.json"
        return (
            registration["qualification"],
            json.loads((folder / "target.auto.tfvars.json").read_bytes()),
            json.loads(policy.read_bytes()) if policy.exists() else None,
        )

    def test_opt_in_binds_metadata_only_to_plan_and_registration(self):
        off, variables, policy = self.selected(False)
        self.assertNotIn("auditPolicySha256", off)
        self.assertNotIn("audit_policy_path", variables)
        self.assertIsNone(policy)
        on, variables, policy = self.selected(True)
        encoded = json.dumps(policy, sort_keys=True, separators=(",", ":")) + "\n"
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        self.assertEqual(on["auditPolicySha256"], digest)
        self.assertEqual(
            variables["audit_policy_path"],
            str(self.registrations / ".plans/audited/sandbox" / f"audit-policy.{digest}.json"),
        )
        metadata, fallback = policy["rules"]
        self.assertEqual(metadata["level"], "Metadata")
        self.assertEqual(
            metadata["resources"], [{"group": "", "resources": ["secrets", "configmaps"]}]
        )
        self.assertIn("create", metadata["verbs"])
        self.assertEqual(fallback, {"level": "None"})
