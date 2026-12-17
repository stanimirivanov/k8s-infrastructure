"""Exercise the same registered checkout inputs used for saved plans."""

import hashlib
import json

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
        script = """
        set -euo pipefail
        source clusters/local-kind/registered-kind/lib/registration.sh
        source clusters/local-kind/registered-kind/lib/plans.sh
        PROVIDER=$PWD ENVIRONMENT=$1 TARGET=$2 DECLARATION_PATH=targets/sandbox.json
        PLAN_ROOT=/private BINDING_SHA256=123 OPERATION=plan INTENT=create
        ENV_REVISION=$(clean_revision)
        read_reviewed_inputs
        echo "$QUALIFICATION"
        profile_variables | jq -c .
        echo "${AUDIT_POLICY:-null}"
        """
        run = self.command("bash", "-c", script, "--", str(environment), target, cwd=self.provider)
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = [json.loads(row) for row in run.stdout.splitlines()]
        self.assertEqual(rows[0], registration["qualification"])
        return rows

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
