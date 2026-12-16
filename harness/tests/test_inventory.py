"""Check the operator surface through the offline harness command."""

from harness.tests.test_stages import HarnessCheckout


class InventoryTests(HarnessCheckout):
    def test_indented_runbook_is_reviewed_without_executing_or_echoing_it(self) -> None:
        guide = self.checkout / "docs/new.md"
        guide.write_text("   ~~~bash\n   touch private-marker\n   ~~~\n")
        result = self.harness("check", "script-sprawl")
        self.assertFalse((self.checkout / "private-marker").exists())
        self.assertNotIn("private-marker", result.stdout + result.stderr)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("docs/new.md: unregistered or changed shell", result.stderr)
        guide.write_text("```sh example\necho sample\n```\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("example=1", result.stdout)

    def test_pinned_runbook_remains_separate_and_reviewed(self) -> None:
        guide = self.checkout / "docs/local-kind-opentofu.md"
        guide.write_text("```bash\njust apply legacy\n```\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1)
        self.assertIn("archived=1", result.stdout)
        self.assertIn("operation=0", result.stdout)
        self.assertIn("changed shell procedure", result.stderr)

    def test_generated_worker_and_non_executable_wrapper_are_visible(self) -> None:
        (self.checkout / "wrapper.sh").write_text("exec python -m worker\n")
        (self.checkout / "generator.py").write_text(
            'worker.write_text(f"#!{python}\\nprint(123)\\n")\nworker.chmod(0o700)\n'
        )
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("generator.py: unregistered or changed generated", result.stderr)
        self.assertIn("wrapper.sh: unregistered shell", result.stderr)
        self.assertIn("generated=1", result.stdout)

    def test_two_import_routes_share_one_target_and_need_registration(self) -> None:
        for name in ("left", "right"):
            (self.checkout / f"scripts/{name}.py").write_text(
                "from .runtime import processes as _implementation\n"
            )
        self.commit_fixture()
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("scripts/left.py: unregistered or changed import route", result.stderr)
        self.assertIn("imports=2", result.stdout)
        self.assertIn("import_targets=1", result.stdout)
        self.assertNotIn(str(self.checkout), result.stdout)

    def test_retargeting_a_registered_alias_needs_review(self) -> None:
        path = self.checkout / "justfile"
        path.write_text(
            path.read_text().replace("alias plan := kind::plan", "alias plan := kind::apply")
        )
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("changed Just alias", result.stderr)

    def test_archive_uses_its_own_manifest_and_never_imports_source(self) -> None:
        from harness.sprawl import archive_summary

        (self.checkout / "scripts/example.py").write_text(
            "from .runtime import processes as _implementation\nraise RuntimeError()\n"
        )
        (self.checkout / "docs/example.md").write_text("```sh archived\nexit 1\n```\n")
        report = archive_summary(self.checkout)
        self.assertIn("imports=1", report)
        self.assertIn("archived=1", report)
        self.assertNotIn(str(self.checkout), report)

    def test_reviewed_procedure_allows_prose_changes_but_refuses_command_drift(self) -> None:
        import re

        guide = self.checkout / "docs/run.md"
        guide.write_text("```sh\nmake verify\n```\n")
        result = self.harness("check", "script-sprawl")
        digest = re.search(r"Current sha256 ([a-f0-9]{64})", result.stderr)
        assert digest is not None
        manifest = self.checkout / "harness/manifest.toml"
        manifest.write_text(
            manifest.read_text().replace(
                "[inventory.runbook]", f'[inventory.runbook]\n"docs/run.md" = "{digest[1]}"'
            )
        )
        guide.write_text("A description.\n\n" + guide.read_text())
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 0, result.stderr)
        guide.write_text(guide.read_text().replace("make verify", "make validate"))
        self.assertEqual(self.harness("check", "script-sprawl").returncode, 1)

    def test_make_forwarder_cannot_grow_a_recipe(self) -> None:
        makefile = self.checkout / "Makefile"
        makefile.write_text(
            makefile.read_text().replace("docs: docs-check", "docs: docs-check\n\t@echo changed")
        )
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("changed Make alias", result.stderr)
