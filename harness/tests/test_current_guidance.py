"""Check the contributors' current instructions against independent owners."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from harness.tests.checkout import HarnessCheckout


class ToolGuidanceTests(HarnessCheckout):
    def test_workflow_and_guide_drift_reports_the_actual_input(self):
        from harness.repository_policy import check_repository

        path = self.checkout / ".github/workflows/validate.yml"
        lines = path.read_text().splitlines()
        locations = []
        for key in ('version: "0.12.5"', "version: v4.1.4", "python-version-file: .python-version"):
            index = next(i for i, line in enumerate(lines) if line.strip() == key)
            locations.append(f".github/workflows/validate.yml:{index + 1}:")
            lines[index] = lines[index].split(":")[0] + ": stale"
        path.write_text("\n".join(lines) + "\n")
        (self.checkout / "README.md").write_text("Python 3.11 and **uv 0.1.0**\n\nHelm\nv3.0.0\n")
        errors = check_repository(self.checkout)
        for location in (
            "README.md:1:",
            "README.md:3:",
            *locations,
        ):
            self.assertTrue(any(error.startswith(location) for error in errors), errors)


class SelectorTests(TestCase):
    def test_collection_checks_method_scope_and_parameter_ids_without_running_examples(self):
        from harness.check_docs import current_instructions
        from harness.references import check_references

        root = Path(self.enterContext(TemporaryDirectory()))
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_kind_just.py").write_text(
            "import pytest\nclass TestApproval:\n"
            "    @pytest.mark.parametrize('name',['a','b'])\n"
            "    def test_confirm(self,name): raise AssertionError('must never run')\n"
        )
        (tests / "test_other.py").write_text("def test_renamed(): pass\n")
        guide = root / "docs/development/registered-kind-lifecycle.md"
        guide.parent.mkdir(parents=True)
        guide.write_text(
            "# Guide\n\n`test_confirm`\n\n`test_renamed`\n\n"
            "```sh\npytest tests/test_kind_just.py::TestApproval::test_confirm[a]\n"
            "pytest tests/test_kind_just.py::TestApproval::test_confirm[c]\n"
            "touch marker\n```\n\n"
            "`tests/test_gone.py` and `tests.test_other.TestGone.test_bad`\n"
            "\n`tests/test_kind_just.py::TestApproval::test_confirm`. `tests.test_kind_just.TestApproval.test_confirm`.\n"
        )
        errors = check_references(root, current_instructions(root))
        self.assertEqual(len(errors), 4, errors)
        for location in (":5:", ":9:", ":13:"):
            self.assertTrue(any(location in message for message in errors), errors)
        self.assertFalse((root / "marker").exists())

    def test_keywords_are_scoped_to_the_documented_suite(self):
        from harness.references import check_references

        root = Path(self.enterContext(TemporaryDirectory()))
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_a.py").write_text("def test_one(): pass\n")
        (tests / "test_b.py").write_text("def test_two(): pass\n")
        examples = [
            ("guide.md", n, f"pytest tests/test_a.py -k '{expr}'")
            for n, expr in enumerate(("one", "two", "one and ("), 1)
        ]
        errors = check_references(root, examples)
        self.assertEqual(len(errors), 2, errors)
        self.assertIn("guide.md:2:", errors[0])
        self.assertIn("guide.md:3:", errors[1])


class PinTests(HarnessCheckout):
    def test_historical_versions_and_archived_commands_do_not_drive_current_pins(self):
        from harness.repository_policy import check_repository

        history = self.checkout / "docs/evaluations/sample.md"
        history.parent.mkdir(parents=True)
        history.write_text("Python 3.9.8, uv 0.1.1 and `tests/test_gone.py`\n")
        (self.checkout / "README.md").write_text(
            "```sh archived\nuv==0.1.0\npytest tests/test_gone.py\n```\n"
            "Python 3.12 and Helm v4.1.4\n"
        )
        self.assertEqual(check_repository(self.checkout), [])

    def test_stale_install_commands_are_located(self):
        from harness.repository_policy import check_repository

        (self.checkout / "README.md").write_text(
            "```sh\npip install 'uv==0.1.0'\n"
            "curl https://get.helm.sh/helm-v1.2.3-linux-amd64.tar.gz\n"
            "uv python install 3.10\n```\n"
        )
        errors = check_repository(self.checkout)
        self.assertEqual([line.split(":")[1] for line in errors], ["2", "3", "4"])

    def test_native_owners_control_downloads_and_setup(self):
        from harness.repository_policy import check_repository

        for name, old in (
            ("clusters/local-kind/iac-pilot/.terraform.lock.hcl", "0.0.4"),
            ("clusters/local-kind/iac-pilot/main.tf", "1.13.10"),
            ("clusters/local-kind/iac-pilot/just-linux-amd64.sha256", "1.59.0"),
            ("clusters/local-kind/minimal-demo/profile.yaml", "0.31.0"),
            ("pyproject.toml", "1.35.0"),
        ):
            path = self.checkout / name
            path.write_text(path.read_text().replace(old, "9.8.7"))
        errors = check_repository(self.checkout)
        for tool in ("kind provider", "kind", "kubectl", "just", "tofu_version"):
            self.assertTrue(
                any(tool in message and "9.8.7" in message for message in errors), errors
            )
