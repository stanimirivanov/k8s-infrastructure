"""Exercise manual stages and the executable inventory via the CLI."""

import re
import shutil
import subprocess
import sys
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from harness.native import run_tool

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_FILES = (
    ".github/actions/setup-pinned-opentofu/action.yml",
    ".github/ISSUE_TEMPLATE/work-item.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/workflows/drift.yml",
    ".github/workflows/kind-plan.yml",
    ".github/workflows/kind-rehearsal.yml",
    ".github/workflows/pr-metadata.yml",
    ".github/workflows/tenant-b-controls.yml",
    ".github/workflows/validate.yml",
    ".gitignore",
    "Makefile",
    "harness/__init__.py",
    "harness/__main__.py",
    "harness/check_docs.py",
    "harness/checks.py",
    "harness/cluster_tree.py",
    "harness/hosted_fixtures.py",
    "harness/manifest.py",
    "harness/manifest.toml",
    "harness/native.py",
    "harness/repository_policy.py",
    "harness/sprawl.py",
    "harness/tests/__init__.py",
    "harness/tests/test_check_docs.py",
    "harness/tests/test_repository_policy.py",
    "justfile",
    "pyproject.toml",
    "scripts/check_docs.py",
    "scripts/repository_policy.py",
)
FIXTURE_DOCUMENTS = {
    "docs/README.md": "# Documentation\n",
    "docs/decisions/README.md": "# Decisions\n",
    "docs/development/dependency-policy.md": "# Dependencies\n",
    "docs/development/harness.md": (
        "# Harness\n\n## TL;DR\n\n## Manual stages\n\n## Check contracts\n\n"
        "## PR quality verification\n\n## Supply chain verification\n\n"
        "## Release asset verification\n\n"
        "## Provider independence\n\n## Extending the harness\n"
    ),
    "docs/development/model-review-qualification.md": "# Advisory model review\n",
    "docs/development/registered-kind-lifecycle.md": "# Registered kind\n\n## Run the offline gate\n",
    "harness/README.md": (
        "# Checks\n\n## TL;DR\n\n## Repair Markdown links\n\n"
        "## Repair repository policy violations\n\n"
        "## Repair script-sprawl violations\n\n## Repair manual stage failures\n\n"
        "## Repair PR quality failures\n\n## Repair supply chain failures\n\n"
        "## Repair release asset failures\n\n"
        "## Repair provider independence failures\n\n"
        "## Repair registered kind plan failures\n"
    ),
    "uv.lock": "",
}


class HarnessCheckout(TestCase):
    def setUp(self) -> None:
        # Keep fixture commits independent of the caller's Git index,
        # worktree, hooks and comparison revision.
        self.enterContext(patch.dict(environ))
        for key in tuple(environ):
            if key.startswith("GIT_"):
                del environ[key]
        environ.update(REFACTOR_BASE="HEAD", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
        self.checkout = Path(self.enterContext(TemporaryDirectory())) / "checkout"
        # Copy explicit fixtures so the suite also works from a source
        # archive and never picks up unrelated checkout files.
        for name in FIXTURE_FILES:
            path = self.checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, path)
        for name, source in FIXTURE_DOCUMENTS.items():
            path = self.checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        subprocess.run(["git", "init", "--quiet", str(self.checkout)], timeout=5, check=True)
        self.commit_fixture()

    def commit_fixture(self) -> None:
        for args in (["add", "."], ["commit", "--quiet", "-m", "baseline"]):
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.test",
                    "-c",
                    "commit.gpgSign=false",
                    "-c",
                    "core.hooksPath=/dev/null",
                    *args,
                ],
                cwd=self.checkout,
                check=True,
                timeout=5,
            )

    def harness(
        self, *arguments: str, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "harness", *arguments],
            cwd=self.checkout,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )


class ManualHarnessTests(HarnessCheckout):
    def test_migration_requires_a_resolvable_local_base(self) -> None:
        env = dict(environ)
        del env["REFACTOR_BASE"]
        result = self.harness("check", "script-sprawl", env=env)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("REFACTOR_BASE", result.stderr)

    def test_sprawl_rejects_unregistered_python_module_without_executable_mode(self) -> None:
        path = self.checkout / "scripts/extra_cli.py"
        path.write_text('if "__main__" == __name__:\n    print("unregistered")\n', encoding="utf-8")
        path.chmod(0o644)

        result = self.harness("check", "script-sprawl")

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("script-sprawl: scripts/extra_cli.py", result.stderr)
        self.assertIn("unregistered runnable Python module", result.stderr)
        self.assertIn("harness/manifest.toml", result.stderr)
        self.assertIn("harness/README.md#repair-script-sprawl-violations", result.stderr)

    def test_test_tree_limit_counts_embedded_programs_and_helpers(self) -> None:
        def program(lines: int) -> str:
            return 'PROGRAM = """\n' + "pass\n" * (lines - 2) + '"""\n'

        for tree in ("tests", "harness/tests"):
            directory = self.checkout / tree
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "helper.py").write_text(program(999))
            (directory / "legacy.py").write_text(program(1001))
            (directory / "boundary.py").write_text(program(1000))
        self.commit_fixture()
        for tree in ("tests", "harness/tests"):
            directory = self.checkout / tree
            (directory / "helper.py").write_text(program(1000))
            (directory / "legacy.py").write_text(program(1002))
            (directory / "boundary.py").write_text(program(999) + "def test_new(): pass\n")
            (directory / "untracked.py").write_text(program(1001))
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        for tree in ("tests", "harness/tests"):
            for name in ("helper", "legacy", "untracked"):
                self.assertIn(f"{tree}/{name}.py: test module grew", result.stderr)
            self.assertIn(f"{tree}/boundary.py: put new tests", result.stderr)
            directory = self.checkout / tree
            for name in ("helper", "untracked", "boundary"):
                (directory / f"{name}.py").write_text(program(999))
            (directory / "legacy.py").write_text(program(1000))
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_refactor_compares_non_runnable_logic_and_large_tests_to_the_base(self) -> None:
        legacy = self.checkout / "scripts/library.py"
        legacy.write_text("def existing():\n    return 1\n")
        tests = self.checkout / "tests"
        tests.mkdir()
        large = tests / "test_large.py"
        original = (
            "# existing\n" * 1000 + "class A:\n    def test_existing(self): pass\nclass B: pass\n"
        )
        large.write_text(original)
        self.commit_fixture()
        large.write_text(
            original.replace("class B: pass", "class B:\n    def test_existing(self): pass")
        )
        extra = self.checkout / "scripts/transport.py"
        extra.write_text("def fetch(): pass\n")
        legacy.write_text("def existing(): return 1\ndef probe(): pass\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("library.py: legacy Python growth (probe)", result.stderr)
        self.assertIn("transport.py: legacy Python growth", result.stderr)
        self.assertIn("test_large.py: put new tests", result.stderr)

        legacy.write_text("def existing():\n    check()\n    return 1\n")
        result = self.harness("check", "script-sprawl")
        self.assertIn("2 to 3 statements", result.stderr)
        extra.rename(self.checkout / "tests/test_transport.py")
        large.write_text(original)
        legacy.write_text("from k8s_infrastructure_provider import existing\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 0, result.stderr)
        missing = self.harness(
            "check", "script-sprawl", env={**environ, "REFACTOR_BASE": "missing"}
        )
        self.assertEqual(missing.returncode, 2, missing.stderr)

    def test_sprawl_identifies_conventional_unguarded_cli_dispatch(self) -> None:
        scripts = self.checkout / "scripts"
        for name, dispatch in (
            ("raises", "raise SystemExit(main())"),
            ("exits", "sys.exit(main())"),
            ("calls", "main()"),
        ):
            (scripts / f"{name}.py").write_text(
                f"import sys\n\ndef main():\n    return 0\n\n{dispatch}\n", encoding="utf-8"
            )
        (self.checkout / "library.py").write_text(
            "def main():\n    raise SystemExit(2)\n\n"
            "if __name__ == 'scripts.library':\n    initialize = True\n",
            encoding="utf-8",
        )

        result = self.harness("check", "script-sprawl")

        self.assertEqual(result.returncode, 1, result.stderr)
        for name in ("raises", "exits", "calls"):
            self.assertIn(f"scripts/{name}.py: unregistered runnable Python module", result.stderr)
        self.assertNotIn("library.py", result.stderr)

    def test_sprawl_rejects_unregistered_composite_steps(self) -> None:
        action = self.checkout / ".github/actions/sample/action.yml"
        action.parent.mkdir(parents=True)
        action.write_text(
            "name: Sample\nruns:\n  using: composite\n  steps:\n"
            "    - name: Setup\n      uses: example/setup@main\n",
            encoding="utf-8",
        )

        result = self.harness("check", "script-sprawl")

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(".github/actions/sample/action.yml: composite / Setup", result.stderr)

    def test_sprawl_rejects_runtime_changes_to_a_registered_composite(self) -> None:
        action = self.checkout / ".github/actions/setup-pinned-opentofu/action.yml"
        action.write_text(
            "name: Set up pinned OpenTofu\nruns:\n  using: node24\n  main: index.js\n",
            encoding="utf-8",
        )

        result = self.harness("check", "script-sprawl")

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("expected a composite action for the registered steps", result.stderr)

    def test_sprawl_rejects_a_skipped_or_removed_composite_step(self) -> None:
        action = self.checkout / ".github/actions/setup-pinned-opentofu/action.yml"
        original = action.read_text(encoding="utf-8")
        for replacement, evidence in (
            (
                original.replace("      with:\n", "      if: false\n      with:\n"),
                "unregistered or changed Actions wiring",
            ),
            (original.split("  steps:", 1)[0] + "  steps: []\n", "missing registered action step"),
        ):
            with self.subTest(evidence=evidence):
                action.write_text(replacement, encoding="utf-8")
                result = self.harness("check", "script-sprawl")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("composite / Install OpenTofu 1.13.10", result.stderr)
                self.assertIn(evidence, result.stderr)

    def test_sprawl_rejects_inline_shell_added_to_an_approved_ci_step(self) -> None:
        workflow = self.checkout / ".github/workflows/validate.yml"
        source = workflow.read_text(encoding="utf-8").replace(
            'run: exec python3 -m harness hosted-check kind-tofu "$RUNNER_TEMP"',
            'run: exec python3 -m harness hosted-check kind-tofu "$RUNNER_TEMP"; echo unreviewed',
        )
        workflow.write_text(source, encoding="utf-8")

        result = self.harness("check", "script-sprawl")

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("script-sprawl: .github/workflows/validate.yml", result.stderr)
        self.assertIn("validate / Validate kind substrate offline", result.stderr)
        self.assertIn("inline shell", result.stderr)
        self.assertIn("python -m harness", result.stderr)

        fingerprint = re.search(r"Current sha256 ([a-f0-9]{64})", result.stderr)
        assert fingerprint is not None
        manifest = self.checkout / "harness/manifest.toml"
        registered = re.sub(
            r'("validate / Validate kind substrate offline"[^\n]*sha256 = ")[a-f0-9]{64}',
            lambda match: match[1] + fingerprint[1],
            manifest.read_text(encoding="utf-8"),
        )
        manifest.write_text(registered, encoding="utf-8")

        updated = self.harness("check", "script-sprawl")
        self.assertEqual(updated.returncode, 1, updated.stderr)
        self.assertIn("validate / Validate kind substrate offline", updated.stderr)
        self.assertIn("inline shell", updated.stderr)
        self.assertIn("single python -m harness command", updated.stderr)

    def test_sprawl_requires_one_registered_harness_command(self) -> None:
        workflow = self.checkout / ".github/workflows/new-check.yml"
        manifest = self.checkout / "harness/manifest.toml"
        initial_manifest = manifest.read_text(encoding="utf-8")

        for command, allowed in (
            ("uv run --locked --offline python -m harness lint", True),
            ("exec python -m harness check workflows-asset", True),
            ("exec python -m harness check workflows-asset; echo unreviewed", False),
            ("exec uv run --locked --offline python -m harness lint", False),
        ):
            with self.subTest(command=command):
                workflow.write_text(
                    f"jobs:\n  check:\n    steps:\n      - id: manifest\n        run: {command}\n",
                    encoding="utf-8",
                )
                manifest.write_text(initial_manifest, encoding="utf-8")
                unregistered = self.harness("check", "script-sprawl")
                self.assertEqual(unregistered.returncode, 1, unregistered.stderr)
                fingerprint = re.search(r"Current sha256 ([a-f0-9]{64})", unregistered.stderr)
                assert fingerprint is not None
                with manifest.open("a", encoding="utf-8") as stream:
                    stream.write(
                        '\n[inventory.ci.".github/workflows/new-check.yml"]\n'
                        f'"check / manifest" = {{ kind = "harness", command = "{command}", '
                        f'sha256 = "{fingerprint[1]}" }}\n'
                    )

                registered = self.harness("check", "script-sprawl")

                if allowed:
                    self.assertEqual(registered.returncode, 0, registered.stderr)
                else:
                    self.assertEqual(registered.returncode, 1, registered.stderr)
                    self.assertIn("check / manifest: inline shell", registered.stderr)

    def test_sprawl_rejects_new_executable_files_and_named_task_targets(self) -> None:
        file = self.checkout / "scripts/new-tool"
        file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        file.chmod(0o755)
        with (self.checkout / "Makefile").open("a", encoding="utf-8") as target:
            target.write("\nnew-check\t:\n\t@true\n")
        with (self.checkout / "justfile").open("a", encoding="utf-8") as target:
            target.write("\nalias new-check := kind::plan\n")

        result = self.harness("check", "script-sprawl")

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("scripts/new-tool: unregistered executable file", result.stderr)
        self.assertIn("Makefile: unregistered Make target 'new-check'", result.stderr)
        self.assertIn("justfile: unregistered Just target 'new-check'", result.stderr)

    def test_sprawl_reads_executable_mode_from_the_git_index(self) -> None:
        file = self.checkout / "scripts/indexed-tool"
        file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        file.chmod(0o644)
        subprocess.run(
            ["git", "add", "--chmod=+x", "--", str(file)],
            cwd=self.checkout,
            timeout=5,
            check=True,
        )

        result = self.harness("check", "script-sprawl")

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("scripts/indexed-tool: unregistered executable file", result.stderr)

    def test_manifest_lint_rejects_an_invalid_ci_entry(self) -> None:
        manifest = self.checkout / "harness/manifest.toml"
        source = manifest.read_text(encoding="utf-8")
        manifest.write_text(
            source.replace(
                '"offline-plan / actions/checkout" = { kind = "declarative"',
                '"offline-plan / actions/checkout" = { kind = "unknown"',
            ),
            encoding="utf-8",
        )

        result = self.harness("lint")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("inventory.ci", result.stderr)
        self.assertIn("offline-plan / actions/checkout", result.stderr)
        self.assertIn("kind", result.stderr)

    def test_stage_and_lint_reject_unknown_stage_names(self) -> None:
        manifest = self.checkout / "harness/manifest.toml"
        source = manifest.read_text(encoding="utf-8")
        manifest.write_text(source.replace('"edit"', '"edti"'), encoding="utf-8")

        for arguments in (("lint",), ("stage", "edit")):
            with self.subTest(arguments=arguments):
                result = self.harness(*arguments)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("unknown stage 'edti'", result.stderr)
                self.assertIn("Fix:", result.stderr)
                self.assertIn("docs/development/harness.md#manual-stages", result.stderr)
                self.assertIn("harness/README.md#repair-manual-stage-failures", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_stage_and_lint_require_the_blocking_sprawl_check(self) -> None:
        manifest = self.checkout / "harness/manifest.toml"
        source = manifest.read_text(encoding="utf-8")
        section = source[source.index("[checks.script-sprawl]") :].split("\n\n", 1)[0]
        for replacement in (
            "",
            section.replace("blocking = true", "blocking = false"),
            section.replace('stages = ["edit", "commit", "pr"]', 'stages = ["pr"]'),
        ):
            manifest.write_text(source.replace(section, replacement), encoding="utf-8")
            for arguments in (("lint",), ("stage", "edit"), ("stage", "commit")):
                with self.subTest(replacement=replacement, arguments=arguments):
                    result = self.harness(*arguments)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn("required blocking check 'script-sprawl'", result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_edit_runs_fast_lint_and_sprawl(self) -> None:
        result = self.harness("stage", "edit")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("fast-lint: passed", result.stdout)
        self.assertIn("script-sprawl: passed", result.stdout)
        self.assertNotIn("markdown-links: passed", result.stdout)
        self.assertNotIn("focused-tests: passed", result.stdout)

    def test_commit_runs_manifest_documentation_and_focused_tests(self) -> None:
        result = self.harness("stage", "commit")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for check_id in (
            "fast-lint",
            "script-sprawl",
            "manifest-lint",
            "markdown-links",
            "repository-policy",
            "focused-tests",
        ):
            self.assertIn(f"{check_id}: passed", result.stdout)

    def test_drift_checks_documentation_and_audit_with_distinct_outcomes(self) -> None:
        make = self.checkout / "make"
        uv = self.checkout / "uv"
        uv.touch(mode=0o700)
        env = {**environ, "PATH": str(self.checkout)}
        diagnostics = (
            (0, 0, "fixture audit found no vulnerabilities"),
            (1, 2, "fixture audit found a vulnerability"),
            (2, 2, "error: error sending request for url (https://api.osv.dev/v1/querybatch)"),
        )
        for stage_status, native_status, diagnostic in diagnostics:
            with self.subTest(stage_status=stage_status):
                make.write_text(
                    "#!/bin/sh\n"
                    'test "$1" = supply-chain || exit 77\n'
                    f"echo '{diagnostic}' >&2\n"
                    f"exit {native_status}\n",
                    encoding="utf-8",
                )
                make.chmod(0o700)

                result = self.harness("stage", "drift", env=env)
                check = self.harness("check", "supply-chain", env=env)

                self.assertEqual(result.returncode, stage_status, result.stderr)
                self.assertEqual(check.returncode, native_status, check.stderr)
                self.assertIn("markdown-links: passed", result.stdout)
                self.assertIn("repository-policy: passed", result.stdout)
                self.assertIn(diagnostic, result.stderr)
                self.assertEqual("supply-chain: passed" in result.stdout, stage_status == 0)
                self.assertEqual("incomplete:" in result.stderr, stage_status == 2)

    def test_drift_keeps_documentation_findings_when_make_is_unavailable(self) -> None:
        document = self.checkout / "broken.md"
        document.write_text("[missing](absent.md)\n", encoding="utf-8")
        result = self.harness("stage", "drift", env={**environ, "PATH": str(self.checkout)})

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("broken.md: missing link target 'absent.md'", result.stdout)
        self.assertIn("incomplete: cannot run make supply-chain", result.stderr)
        self.assertNotIn("supply-chain: passed", result.stdout)
        self.assertNotIn("markdown-links: passed", result.stdout)

    def test_edit_preserves_native_lint_diagnostics(self) -> None:
        path = self.checkout / "scripts/broken_lint.py"
        path.write_text("unexpected_name()\n", encoding="utf-8")

        result = self.harness("stage", "edit")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("F821", result.stdout + result.stderr)
        self.assertIn("scripts/broken_lint.py", result.stdout + result.stderr)
        self.assertIn("fast-lint: pyproject.toml", result.stderr)
        self.assertIn("Fix:", result.stderr)
        self.assertIn("docs/development/harness.md#manual-stages", result.stderr)

    def test_ruff_configuration_error_keeps_native_status(self) -> None:
        (self.checkout / "ruff.toml").write_text("line-length = nope\n", encoding="utf-8")

        for arguments in (("check", "fast-lint"), ("stage", "edit")):
            with self.subTest(arguments=arguments):
                result = self.harness(*arguments)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("Failed to parse", result.stderr)
                self.assertNotIn("incomplete", result.stderr)

    def test_focused_tests_keep_native_status_and_bound_each_output_stream(self) -> None:
        path = self.checkout / "harness/tests/test_check_docs.py"
        path.write_text(
            "import sys\n"
            'print("stdout from unittest", "x" * 100000)\n'
            'print("stderr from unittest", "y" * 100000, file=sys.stderr)\n'
            "raise SystemExit(7)\n",
            encoding="utf-8",
        )

        result = self.harness("check", "focused-tests")

        self.assertEqual(result.returncode, 7)
        for stream, label in ((result.stdout, "stdout"), (result.stderr, "stderr")):
            with self.subTest(stream=label):
                self.assertIn(f"{label} from unittest", stream)
                self.assertIn("Native diagnostic output truncated", stream)
                self.assertLess(len(stream), 70000)
        self.assertIn("unittest exited with status 7", result.stderr)

    def test_sprawl_reports_git_failure_as_incomplete(self) -> None:
        git = self.checkout / "git"
        git.write_text("#!/bin/sh\necho 'fixture Git failure' >&2\nexit 17\n", encoding="utf-8")
        git.chmod(0o755)

        result = self.harness("check", "script-sprawl", env={**environ, "PATH": str(self.checkout)})

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("incomplete: Git ls-files exited with status 17", result.stderr)
        self.assertIn("fixture Git failure", result.stderr)

    def test_native_tool_has_a_deadline_when_it_keeps_its_streams_open(self) -> None:
        with self.assertRaises(subprocess.TimeoutExpired):
            run_tool(
                [sys.executable, "-c", "import time; time.sleep(25)"],
                self.checkout,
                timeout=1,
            )

    def test_edit_reports_unavailable_ruff_as_incomplete(self) -> None:
        result = subprocess.run(
            [sys.executable, "-E", "-S", "-m", "harness", "stage", "edit"],
            cwd=self.checkout,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("fast-lint: pyproject.toml: incomplete: Ruff is unavailable", result.stderr)
        self.assertIn("incomplete: markdown-it-py is unavailable", result.stderr)
        self.assertIn("make bootstrap", result.stderr)
        self.assertNotIn("fast-lint: passed", result.stdout)
