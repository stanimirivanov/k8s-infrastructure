"""Exercise the offline adapter report with synthetic caller and archive changes."""

import json
import subprocess

from harness.tests.checkout import HarnessCheckout


class AdapterReportTests(HarnessCheckout):
    def setUp(self):
        super().setUp()
        self.path = self.checkout / "scripts/example.py"
        self.path.write_text(
            "import sys\nfrom .group import api as _implementation\nsys.modules[__name__] = _implementation\n"
        )
        (self.checkout / "scripts/group").mkdir()
        (self.checkout / "scripts/group/api.py").write_text("def moved(): return 42\n")
        (self.checkout / "scripts/entry.py").write_text("from .example import run\n")
        (self.checkout / "docs/old.md").write_text(
            "```sh\necho moved\n```\n```sh\necho removed\n```\n"
        )
        self.commit_fixture()
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=self.checkout, text=True
        ).strip()
        manifest = self.checkout / "harness/manifest.toml"
        manifest.write_text(manifest.read_text().split("[adapters]")[0])
        with manifest.open("a") as stream:
            stream.write(f'''
[adapters]
baseline = "{revision}"
[adapters.pins.fixture]
provider = "{revision}"
consumer = "reviewed fixture"
roots = ["scripts.entry"]
[adapters.families.example]
prefixes = ["scripts.group"]
owner = "fixture"
exit_test = "replay"
''')
        self.revision = revision
        (self.checkout / "scripts/entry.py").unlink()

    def report(self):
        result = self.harness("adapters")
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return json.loads(result.stdout)

    def test_scopes_fixture_and_archive_evidence_without_executing_callers(self):
        (self.checkout / "tests").mkdir()
        (self.checkout / "tests/test_case.py").write_text('patch("scripts.example.run")\n')
        report = self.report()
        route = report["routes"]["scripts.example"]
        self.assertEqual(route["status"], "added")
        self.assertEqual(route["use"], ["fixture-only", "historically-pinned"])
        self.assertEqual(route["pins"]["fixture"], ["scripts.entry", "scripts.example"])
        self.assertEqual(route["family"], "example")
        self.assertIn("tests/test_case.py:1", str(route["callers"]))

    def test_detects_removed_and_ambiguous_routes(self):
        (self.checkout / "scripts/check_docs.py").unlink()
        self.path.write_text(
            "from .group import other as _implementation\n" + self.path.read_text()
        )
        routes = self.report()["routes"]
        self.assertEqual(routes["scripts.check_docs"]["status"], "removed")
        self.assertEqual(routes["scripts.example"]["status"], "ambiguous")

    def test_distinguishes_documentation_runtime_and_unresolved_imports(self):
        self.assertEqual(
            self.report()["routes"]["scripts.example"]["use"], ["unknown", "historically-pinned"]
        )
        (self.checkout / "docs/example.md").write_text("```sh\npython -m scripts.example\n```\n")
        (self.checkout / "scripts/client.py").write_text(
            'from scripts import example\nimport_module(".example", __package__)\nimport_module(name)\n'
        )
        report = self.report()
        route = report["routes"]["scripts.example"]
        self.assertEqual(route["use"], ["documented-public", "runtime", "historically-pinned"])
        self.assertEqual(
            sorted(route["callers"]["runtime"]),
            ["scripts/client.py:1 (import)", "scripts/client.py:2 (dynamic)"],
        )
        self.assertIn("scripts/client.py:3", report["computed"])
        self.assertEqual(report["routes"]["scripts.client"]["status"], "ambiguous")

    def test_distinguishes_moves_from_removed_definitions_and_procedures(self):
        (self.checkout / "scripts/group/api.py").rename(self.checkout / "scripts/group/moved.py")
        (self.checkout / "scripts/group/added.py").write_text("def fresh(): pass\n")
        (self.checkout / "docs/old.md").unlink()
        (self.checkout / "docs/new.md").write_text("```sh\necho moved\n```\n")
        comparison = self.report()["comparison"]
        self.assertEqual(comparison["python_functions"]["moved"], 1)
        self.assertEqual(comparison["python_functions"]["added"], 1)
        self.assertEqual(comparison["active_procedures"]["removed"], 1)

        self.assertEqual(comparison["active_procedures"]["moved"], 1)

    def test_missing_provider_history_is_incomplete(self):
        manifest = self.checkout / "harness/manifest.toml"
        manifest.write_text(
            manifest.read_text().replace(
                f'provider = "{self.revision}"', 'provider = "' + "0" * 40 + '"'
            )
        )
        result = self.harness("adapters")
        self.assertEqual(result.returncode, 2)
        self.assertIn("incomplete evidence", result.stderr)
