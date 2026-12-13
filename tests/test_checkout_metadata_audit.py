"""Exercise the same registered checkout inputs used for saved plans."""

import hashlib
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CheckoutAuditTest(unittest.TestCase):
    def selected(self, enabled):
        declaration = {"profile": "kind-perfeng-checkout", "httpsPort": 18459}
        if enabled:
            declaration["metadataAudit"] = True
        script = """
        set -eu
        source clusters/local-kind/registered-kind/lib/registration.sh
        source clusters/local-kind/registered-kind/lib/plans.sh
        digest() { sha256sum | cut -d ' ' -f1; }
        DECLARATION=$1 PLAN_ROOT=/private CLUSTER=checkout-disposable BINDING_SHA256=123
        select_profile
        echo "$QUALIFICATION"
        profile_variables | jq -c .
        echo "${AUDIT_POLICY:-null}"
        """
        run = subprocess.run(
            ["bash", "-c", script, "--", json.dumps(declaration)],
            check=True,
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
        return [json.loads(row) for row in run.stdout.splitlines()]

    def test_opt_in_binds_metadata_only_to_plan_and_registration(self):
        off, variables, policy = self.selected(False)
        self.assertNotIn("auditPolicySha256", off)
        self.assertNotIn("audit_policy_path", variables)
        self.assertIsNone(policy)
        on, variables, policy = self.selected(True)
        encoded = json.dumps(policy, sort_keys=True, separators=(",", ":")) + "\n"
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        self.assertEqual(on["auditPolicySha256"], digest)
        self.assertEqual(variables["audit_policy_path"], f"/private/audit-policy.{digest}.json")
        metadata, fallback = policy["rules"]
        self.assertEqual(metadata["level"], "Metadata")
        self.assertEqual(
            metadata["resources"], [{"group": "", "resources": ["secrets", "configmaps"]}]
        )
        self.assertIn("create", metadata["verbs"])
        self.assertEqual(fallback, {"level": "None"})
