"""Test isolated harness command invocations."""

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tomllib
from contextlib import redirect_stderr, suppress
from io import StringIO
from itertools import chain, repeat
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from harness import check_docs, checks, native, repository_policy
from scripts import check_docs as legacy_check_docs
from scripts import repository_policy as legacy_repository_policy

ROOT = Path(__file__).resolve().parents[2]


class CompatibilityImportTests(TestCase):
    def test_legacy_imports_expose_both_checks(self) -> None:
        self.assertIs(legacy_check_docs.validate_links, check_docs.validate_links)
        self.assertIs(legacy_repository_policy.check_repository, repository_policy.check_repository)
        self.assertIs(legacy_repository_policy.check_pr_event, repository_policy.check_pr_event)


class HarnessCommandTests(TestCase):
    def setUp(self) -> None:
        self.checkout = Path(self.enterContext(TemporaryDirectory()))
        shutil.copytree(
            ROOT / "harness",
            self.checkout / "harness",
            ignore=shutil.ignore_patterns("tests", "__pycache__", "*.md"),
        )

    def python(
        self,
        *arguments: str,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        use_locked_dependencies: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        site_option = "-s" if use_locked_dependencies else "-S"
        return subprocess.run(
            [sys.executable, "-B", "-E", site_option, "-X", "utf8", *arguments],
            cwd=cwd or self.checkout,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )

    def test_discovery_describes_checks_without_loading_implementations(self) -> None:
        for module in ("check_docs", "repository_policy"):
            (self.checkout / "harness" / f"{module}.py").write_text(
                "raise AssertionError('discovery loaded a check implementation')\n",
                encoding="utf-8",
            )
        listed = self.python("-m", "harness", "list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("markdown-links", listed.stdout)
        self.assertIn("repository-policy", listed.stdout)
        self.assertIn("Stages: commit, pr", listed.stdout)
        explained = self.python("-m", "harness", "explain", "markdown-links")
        self.assertEqual(explained.returncode, 0, explained.stderr)
        self.assertIn("Guide: docs/development/harness.md#check-contracts", explained.stdout)
        self.assertIn("Remediation: harness/README.md#repair-markdown-links", explained.stdout)
        self.assertNotIn("repository-policy", explained.stdout)

    def test_retired_model_review_is_unknown_to_discovery_and_dispatch(self) -> None:
        listed = self.python("-m", "harness", "list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertNotIn("model-review", listed.stdout)
        for command in ("explain", "check"):
            with self.subTest(command=command):
                result = self.python("-m", "harness", command, "model-review")
                self.assertEqual(result.returncode, 2)
                self.assertIn("unknown check 'model-review'", result.stderr)

    def install_make_fixture(self, source: str) -> dict[str, str]:
        script = self.checkout / "make.py"
        script.write_text(source, encoding="utf-8")
        make = self.checkout / "make"
        make.write_text(
            f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -E -S -X utf8 "
            f'{shlex.quote(str(script))} "$@"\n',
            encoding="utf-8",
        )
        make.chmod(0o755)
        return {**os.environ, "PATH": str(self.checkout)}

    def test_kind_plan_preserves_native_success_with_staged_inputs(self) -> None:
        staged_inputs = {
            "KIND_TEST_JUST": str(self.checkout / "tools/just"),
            "KIND_TEST_LEGACY_JUSTFILE": str(self.checkout / "legacy/justfile"),
            "KIND_TEST_QUALIFIED_CHECKOUT": str(self.checkout / "qualified"),
            "KIND_TEST_PRE_EXTRACTION_CHECKOUT": str(self.checkout / "pre-extraction"),
        }
        env = self.install_make_fixture(
            "import os\n"
            "import sys\n"
            "from pathlib import Path\n"
            "assert sys.argv[1:] == ['kind-plan-check']\n"
            "assert Path.cwd() == Path(__file__).resolve().parent\n"
            f"assert all(os.environ[key] == value for key, value in {staged_inputs!r}.items())\n"
            "print('native Bash and Just evidence')\n"
            "print('native fixture results', file=sys.stderr)\n"
        )

        result = self.python("-m", "harness", "check", "kind-plan", env=env | staged_inputs)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "native Bash and Just evidence\n")
        self.assertEqual(result.stderr, "native fixture results\n")

    def test_kind_plan_preserves_native_failure_and_reports_missing_just(self) -> None:
        native_diagnostic = "Set KIND_TEST_JUST to the absolute path to the pinned just binary."
        env = self.install_make_fixture(
            "import os\n"
            "import sys\n"
            "assert sys.argv[1:] == ['kind-plan-check']\n"
            "assert 'KIND_TEST_JUST' not in os.environ\n"
            f"print({native_diagnostic!r}, file=sys.stderr)\n"
            "sys.exit(2)\n"
        )
        env.pop("KIND_TEST_JUST", None)

        result = self.python("-m", "harness", "check", "kind-plan", env=env)

        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith(f"{native_diagnostic}\n"))
        self.assertIn("kind-plan: Makefile: incomplete: KIND_TEST_JUST is unset", result.stderr)
        self.assertIn("make kind-plan-check exited with status 2", result.stderr)
        self.assertIn(
            "Remediation: harness/README.md#repair-registered-kind-plan-failures", result.stderr
        )

    def test_pr_quality_allows_wheel_replay_but_bounds_full_verification(self) -> None:
        env = self.install_make_fixture("import sys\nassert sys.argv[1:] == ['verify']\n")
        manifest = tomllib.loads((self.checkout / "harness/manifest.toml").read_text())
        for elapsed, expected in ((601, 0), (1200, 2)):
            with (
                self.subTest(elapsed=elapsed),
                patch.dict(os.environ, env),
                patch.object(native, "monotonic", side_effect=chain([0], repeat(elapsed))),
                redirect_stderr(StringIO()) as errors,
            ):
                status = checks.run_check(self.checkout, manifest, "pr-quality")
                self.assertEqual(status, expected, errors.getvalue())
                if expected:
                    self.assertIn(
                        "incomplete: make verify timed out after 1200s", errors.getvalue()
                    )

    def test_pr_quality_preserves_complete_native_verify_output(self) -> None:
        env = self.install_make_fixture(
            "import sys\n"
            "from pathlib import Path\n"
            "assert sys.argv[1:] == ['verify']\n"
            "assert Path.cwd() == Path(__file__).resolve().parent\n"
            "print('configuration and chart evidence')\n"
            "print('native test evidence\\n' * 5000 + 'Ran 516 tests', file=sys.stderr)\n"
        )

        result = self.python("-m", "harness", "check", "pr-quality", env=env)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "configuration and chart evidence\n")
        self.assertTrue(result.stderr.endswith("Ran 516 tests\n"))
        self.assertEqual(
            len(result.stderr), len("native test evidence\n" * 5000 + "Ran 516 tests\n")
        )

    def test_pr_quality_preserves_native_failure_with_bounded_output(self) -> None:
        env = self.install_make_fixture(
            "import sys\n"
            "print('configuration check failed', file=sys.stderr, flush=True)\n"
            "print('x' * 600_000)\n"
            "print('y' * 600_000, file=sys.stderr)\n"
            "sys.exit(7)\n"
        )

        result = self.python("-m", "harness", "check", "pr-quality", env=env)

        self.assertEqual(result.returncode, 7)
        self.assertTrue(result.stderr.startswith("configuration check failed\n"))
        for stream in (result.stdout, result.stderr):
            self.assertLess(len(stream), 600_000)
            self.assertIn("Native diagnostic output truncated", stream)
        self.assertIn("make verify exited with status 7", result.stderr)

    def test_pr_quality_reports_missing_make_as_incomplete(self) -> None:
        result = self.python(
            "-m", "harness", "check", "pr-quality", env={**os.environ, "PATH": str(self.checkout)}
        )

        self.assertEqual(result.returncode, 2)
        self.assertIn("pr-quality: Makefile: incomplete: cannot run make verify", result.stderr)
        self.assertIn("Remediation: harness/README.md#repair-pr-quality-failures", result.stderr)

    def test_pr_quality_reports_missing_helm_with_native_failure(self) -> None:
        native_diagnostic = "Helm v4.1.4 is required for resource-metrics rendering"
        env = self.install_make_fixture(
            f"import sys\nprint({native_diagnostic!r}, file=sys.stderr)\nsys.exit(2)\n"
        )

        result = self.python("-m", "harness", "check", "pr-quality", env=env)

        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith(f"{native_diagnostic}\n"))
        self.assertIn("pr-quality: Makefile: incomplete: Helm v4.1.4 is unavailable", result.stderr)
        self.assertIn("make verify exited with status 2", result.stderr)

    def isolated_make_environment(self) -> tuple[Path, dict[str, str]]:
        shutil.copyfile(ROOT / "Makefile", self.checkout / "Makefile")
        make = shutil.which("make")
        if make is None:
            self.fail("Make is required for Make target tests")
        tools = Path(self.enterContext(TemporaryDirectory(dir=self.checkout)))
        (tools / "make").symlink_to(Path(make).resolve())
        env: dict[str, str] = {**os.environ, "PATH": str(tools), "LC_ALL": "C"}
        # Run the copied target as a standalone Make invocation.
        for name in (
            "MAKELEVEL",
            "MAKEFILES",
            "MAKEFLAGS",
            "MFLAGS",
            "MAKEOVERRIDES",
            "GNUMAKEFLAGS",
        ):
            env.pop(name, None)
        return tools, env

    def run_supply_chain(
        self,
        *,
        lock_status: int = 0,
        export_status: int = 0,
        empty_export: bool = False,
        hash_status: int = 0,
        audit_status: int = 0,
        audit_diagnostic: str = "",
        uv_available: bool = True,
    ) -> tuple[subprocess.CompletedProcess[str], subprocess.CompletedProcess[str]]:
        tools, env = self.isolated_make_environment()
        if uv_available:
            source = (
                "import sys\n"
                "match sys.argv[1:]:\n"
                "    case ['lock', '--check']:\n"
                "        print('native lock result', file=sys.stderr)\n"
                f"        sys.exit({lock_status})\n"
                "    case ['export', '--locked', '--offline', '--all-groups', '--all-extras',\n"
                "          '--no-emit-project', '--no-header', '--quiet']:\n"
                f"        if not {empty_export}: print('reviewed pins')\n"
                f"        sys.exit({export_status})\n"
                "    case ['run', '--locked', '--isolated', '--only-group', 'audit', 'python',\n"
                "          '-m', 'harness', 'check-export']:\n"
                "        assert sys.stdin.read() == 'reviewed pins\\n'\n"
                f"        if {hash_status}: sys.exit('requirement does not contain a hash')\n"
                "        print('Locked export hash preflight passed')\n"
                "    case ['audit', '--locked']:\n"
                "        print('native audit evidence')\n"
                f"        print({audit_diagnostic!r}, file=sys.stderr)\n"
                f"        sys.exit({audit_status})\n"
                "    case _:\n"
                "        sys.exit('unexpected uv arguments: ' + repr(sys.argv[1:]))\n"
            )
            uv = tools / "uv"
            uv.write_text(
                f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -E -S -X utf8 "
                f'-c {shlex.quote(source)} "$@"\n',
                encoding="utf-8",
            )
            uv.chmod(0o755)

        native = subprocess.run(
            ["make", "supply-chain"],
            cwd=self.checkout,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
        harness = self.python("-m", "harness", "check", "supply-chain", env=env)
        return native, harness

    def test_supply_chain_preserves_native_lock_then_audit(self) -> None:
        native, harness = self.run_supply_chain(audit_diagnostic="No known vulnerabilities")

        self.assertEqual(native.returncode, 0, native.stderr)
        self.assertEqual(
            native.stdout,
            "uv lock --check\nLocked export hash preflight passed\nuv audit --locked\nnative audit evidence\n",
        )
        self.assertEqual(native.stderr, "native lock result\nNo known vulnerabilities\n")
        self.assertEqual(harness.returncode, native.returncode, harness.stderr)
        self.assertEqual(harness.stdout, native.stdout)
        self.assertEqual(harness.stderr, native.stderr)

    def test_empty_export_stops_before_preflight_and_audit(self) -> None:
        for result in self.run_supply_chain(empty_export=True):
            self.assertEqual(result.returncode, 2)
            self.assertIn("Empty locked export", result.stderr)
            self.assertNotIn("native audit evidence", result.stdout)

    def test_partial_export_or_missing_hash_stops_before_advisory_access(self) -> None:
        for export_status, hash_status in ((1, 0), (0, 1)):
            with self.subTest(export_status=export_status, hash_status=hash_status):
                native, harness = self.run_supply_chain(
                    export_status=export_status, hash_status=hash_status
                )
                self.assertEqual(native.returncode, 2, native.stderr)
                self.assertEqual(harness.returncode, 2, harness.stderr)
                self.assertNotIn("native audit evidence", harness.stdout)
                if hash_status:
                    self.assertIn("does not contain a hash", harness.stderr)

    def test_supply_chain_reports_missing_uv_with_native_failure(self) -> None:
        native, harness = self.run_supply_chain(uv_available=False)

        self.assertEqual(native.returncode, 2, native.stderr)
        self.assertEqual(native.stdout, "uv lock --check\n")
        self.assertIn("uv", native.stderr)
        self.assertEqual(harness.returncode, native.returncode, harness.stderr)
        self.assertEqual(harness.stdout, native.stdout)
        self.assertTrue(harness.stderr.startswith(native.stderr))
        self.assertIn(
            "supply-chain: Makefile: incomplete: uv is unavailable on PATH", harness.stderr
        )
        self.assertIn("make supply-chain exited with status 2", harness.stderr)

    def test_supply_chain_reports_unavailable_osv_data_as_incomplete(self) -> None:
        for diagnostic in (
            "error: Network connectivity is disabled, but the requested data wasn't found "
            "in the cache for: `https://api.osv.dev/v1/querybatch`",
            "error: error sending request for url (https://api.osv.dev/v1/querybatch)\n"
            "  Caused by: client error (Connect)",
            "error: error decoding response body for url (https://api.osv.dev/v1/querybatch)",
            "error: HTTP status server error (503 Service Unavailable) for url "
            "(https://api.osv.dev/v1/querybatch)",
            "error: HTTP status client error (429 Too Many Requests) for url "
            "(https://api.osv.dev/v1/vulns/PYSEC-2026-1)",
        ):
            with self.subTest(diagnostic=diagnostic):
                native, harness = self.run_supply_chain(audit_status=2, audit_diagnostic=diagnostic)

                self.assertEqual(native.returncode, 2, native.stderr)
                self.assertEqual(harness.returncode, native.returncode, harness.stderr)
                self.assertEqual(harness.stdout, native.stdout)
                self.assertTrue(harness.stderr.startswith(native.stderr))
                self.assertIn(
                    "supply-chain: Makefile: incomplete: OSV advisory data unavailable",
                    harness.stderr,
                )

    def test_supply_chain_rejects_a_stale_lock_without_running_audit(self) -> None:
        native, harness = self.run_supply_chain(lock_status=2)

        self.assertEqual(native.returncode, 2, native.stderr)
        self.assertEqual(harness.returncode, native.returncode, harness.stderr)
        self.assertEqual(harness.stdout, native.stdout)
        self.assertEqual(harness.stdout, "uv lock --check\n")
        self.assertTrue(harness.stderr.startswith(native.stderr))
        self.assertIn("make supply-chain exited with status 2", harness.stderr)
        self.assertNotIn("incomplete:", harness.stderr)

    def test_supply_chain_keeps_a_vulnerability_finding_as_a_rejection(self) -> None:
        native, harness = self.run_supply_chain(
            audit_status=1,
            audit_diagnostic="Found 1 known vulnerability\nAdvisory: https://osv.dev/vulnerability/test",
        )

        self.assertEqual(native.returncode, 2, native.stderr)
        self.assertEqual(harness.returncode, native.returncode, harness.stderr)
        self.assertEqual(harness.stdout, native.stdout)
        self.assertTrue(harness.stderr.startswith(native.stderr))
        self.assertIn("make supply-chain exited with status 2", harness.stderr)
        self.assertNotIn("incomplete:", harness.stderr)

    def test_workflows_asset_preserves_native_success(self) -> None:
        env = self.install_make_fixture(
            "import sys\n"
            "from pathlib import Path\n"
            "assert sys.argv[1:] == ['workflows-asset-check']\n"
            "assert Path.cwd() == Path(__file__).resolve().parent\n"
            "print('native release asset verification')\n"
            "print('native render diagnostics', file=sys.stderr)\n"
        )

        result = self.python("-m", "harness", "check", "workflows-asset", env=env)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "native release asset verification\n")
        self.assertEqual(result.stderr, "native render diagnostics\n")

    def test_workflows_asset_preserves_native_failure(self) -> None:
        env = self.install_make_fixture(
            "import sys\n"
            "assert sys.argv[1:] == ['workflows-asset-check']\n"
            "print('Pinned networking Helm render failed; no cluster access performed')\n"
            "print('make: *** [network-asset-check] Error 1', file=sys.stderr)\n"
            "sys.exit(2)\n"
        )

        for tool in ("uv", "helm"):
            (self.checkout / tool).symlink_to(sys.executable)

        result = self.python("-m", "harness", "check", "workflows-asset", env=env)

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Pinned networking Helm render failed", result.stdout)
        self.assertTrue(result.stderr.startswith("make: *** [network-asset-check] Error 1\n"))
        self.assertIn("workflows-asset: Makefile: make workflows-asset-check exited", result.stderr)
        self.assertIn("harness/README.md#repair-release-asset-failures", result.stderr)
        self.assertNotIn("incomplete:", result.stderr)

    def test_workflows_asset_reports_missing_tools_with_native_failure(self) -> None:
        for missing, diagnostic in (
            ("uv", "uv is unavailable on PATH"),
            ("helm", "Helm v4.1.4 is unavailable on PATH"),
        ):
            with self.subTest(missing=missing):
                tools, env = self.isolated_make_environment()
                commands = "uv run --locked --offline --no-sync python -m scripts.delegated_argo asset-check\n"
                if missing == "uv":
                    (tools / "helm").symlink_to(sys.executable)
                else:
                    uv = tools / "uv"
                    source = (
                        "import shutil\n"
                        "import sys\n"
                        "assert sys.argv[1:6] == ['run', '--locked', '--offline', '--no-sync', 'python']\n"
                        "if sys.argv[6:] == ['-m', 'scripts.delegated_argo', 'asset-check']:\n"
                        "    print('native delegated Argo evidence')\n"
                        "elif sys.argv[6:] == ['-m', 'scripts.network', 'asset-check']:\n"
                        "    assert shutil.which('helm') is None\n"
                        "    sys.exit('native Helm render failure')\n"
                        "else:\n"
                        "    sys.exit('unexpected asset check: ' + repr(sys.argv[6:]))\n"
                    )
                    uv.write_text(
                        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -E -S -X utf8 "
                        f'-c {shlex.quote(source)} "$@"\n',
                        encoding="utf-8",
                    )
                    uv.chmod(0o755)
                    commands += (
                        "native delegated Argo evidence\n"
                        "uv run --locked --offline --no-sync python -m scripts.network asset-check\n"
                    )

                native = subprocess.run(
                    ["make", "workflows-asset-check"],
                    cwd=self.checkout,
                    env=env,
                    capture_output=True,
                    encoding="utf-8",
                    timeout=10,
                    check=False,
                )
                result = self.python("-m", "harness", "check", "workflows-asset", env=env)

                self.assertEqual(native.returncode, 2, native.stderr)
                self.assertEqual(native.stdout, commands)
                self.assertEqual(result.returncode, native.returncode, result.stderr)
                self.assertEqual(result.stdout, native.stdout)
                self.assertTrue(result.stderr.startswith(native.stderr))
                self.assertIn(f"workflows-asset: Makefile: incomplete: {diagnostic}", result.stderr)
                self.assertEqual(result.stderr.count("incomplete:"), 1)
                self.assertIn("make workflows-asset-check exited with status 2", result.stderr)

    def test_kind_plan_sigterm_forwards_partial_output_and_stops_make(self) -> None:
        stdout, stderr = self.assert_sigterm_stops_make("kind-plan")

        self.assertEqual(stdout, "partial Make stdout\n")
        self.assertEqual(stderr, "partial Make stderr\n")

    def test_pr_quality_sigterm_stops_make(self) -> None:
        self.assertEqual(self.assert_sigterm_stops_make("pr-quality"), ("", ""))

    def test_supply_chain_sigterm_forwards_partial_output_and_stops_make(self) -> None:
        stdout, stderr = self.assert_sigterm_stops_make("supply-chain")

        self.assertEqual(stdout, "partial Make stdout\n")
        self.assertEqual(stderr, "partial Make stderr\n")

    def test_workflows_asset_sigterm_forwards_partial_output_and_stops_make(self) -> None:
        stdout, stderr = self.assert_sigterm_stops_make("workflows-asset")

        self.assertEqual(stdout, "partial Make stdout\n")
        self.assertEqual(stderr, "partial Make stderr\n")

    def assert_sigterm_stops_make(self, check_id: str) -> tuple[str, str]:
        pid_file = self.checkout / "make.pid"
        env = self.install_make_fixture(
            "import os\n"
            "import sys\n"
            "from pathlib import Path\n"
            "from time import sleep\n"
            "print('partial Make stdout', flush=True)\n"
            "print('partial Make stderr', file=sys.stderr, flush=True)\n"
            "pid = Path('make.pid.tmp')\n"
            "pid.write_text(str(os.getpid()), encoding='utf-8')\n"
            "pid.replace('make.pid')\n"
            "sleep(30)\n"
        )
        with subprocess.Popen(
            [sys.executable, "-E", "-S", "-X", "utf8", "-m", "harness", "check", check_id],
            cwd=self.checkout,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        ) as process:
            try:
                deadline = monotonic() + 5
                while not pid_file.exists() and process.poll() is None and monotonic() < deadline:
                    sleep(0.01)
                self.assertTrue(pid_file.exists(), "Make did not announce its process ID")
                make_pid = int(pid_file.read_text(encoding="utf-8"))

                process.terminate()
                stdout, stderr = process.communicate(timeout=5)

                with self.assertRaises(ProcessLookupError):
                    os.kill(make_pid, 0)
                self.assertEqual(process.returncode, 128 + signal.SIGTERM, stderr)
                return stdout, stderr
            finally:
                process.kill()
                process.wait(timeout=5)
                with suppress(FileNotFoundError, ProcessLookupError):
                    os.killpg(int(pid_file.read_text(encoding="utf-8")), signal.SIGKILL)

    def test_markdown_check_keeps_module_and_absolute_path_commands(self) -> None:
        scripts = self.checkout / "scripts"
        scripts.mkdir()
        executable = scripts / "check_docs.py"
        shutil.copyfile(ROOT / "scripts/check_docs.py", executable)
        outside = Path(self.enterContext(TemporaryDirectory()))
        document = self.checkout / "README.md"

        for text, exit_code, stdout in (
            ("# Guide\n", 0, "Validated local Markdown links and anchors.\n"),
            ("[missing](missing.md)\n", 1, "README.md: missing link target 'missing.md'\n"),
        ):
            with self.subTest(exit_code=exit_code):
                document.write_text(text, encoding="utf-8")
                for command in (
                    self.python("-m", "scripts.check_docs", use_locked_dependencies=True),
                    self.python(str(executable), cwd=outside, use_locked_dependencies=True),
                ):
                    self.assertEqual(
                        (command.returncode, command.stdout, command.stderr),
                        (exit_code, stdout, ""),
                    )
                harness = self.python(
                    "-m", "harness", "check", "markdown-links", use_locked_dependencies=True
                )
                self.assertEqual(harness.returncode, exit_code, harness.stderr)
                self.assertEqual(harness.stdout, stdout)
                if exit_code:
                    self.assertIn(
                        "Remediation: harness/README.md#repair-markdown-links", harness.stderr
                    )

    def test_repository_policy_preserves_pr_event_output_and_exemption(self) -> None:
        event_path = self.checkout / "event.json"
        env = {**os.environ, "GITHUB_EVENT_PATH": str(event_path)}
        success = "repository-policy: repository policy checks passed\n"
        guidance = (
            "repository-policy: .: Check Markdown, required guidance, contributor templates, "
            "ADRs, and optional PR metadata.\n"
            "  Fix: Address the repository or event rule in the native diagnostic.\n"
            "  Guide: docs/development/harness.md#check-contracts\n"
            "  Remediation: harness/README.md#repair-repository-policy-violations\n"
        )
        for author, body, exit_code, stdout in (
            ("contributor", "Closes #109", 0, success),
            (
                "contributor",
                "`Closes #109`",
                1,
                "pull_request.body: include a visible closing issue reference\n"
                "repository-policy: found 1 violation(s)\n",
            ),
            ("dependabot[bot]", None, 0, success),
        ):
            with self.subTest(author=author, body=body):
                event_path.write_text(
                    json.dumps({"pull_request": {"body": body, "user": {"login": author}}}),
                    encoding="utf-8",
                )
                legacy = self.python(
                    "-m",
                    "scripts.repository_policy",
                    "--pr-event",
                    cwd=ROOT,
                    env=env,
                    use_locked_dependencies=True,
                )
                self.assertEqual(
                    (legacy.returncode, legacy.stdout, legacy.stderr), (exit_code, stdout, "")
                )
                harness = self.python(
                    "-m",
                    "harness",
                    "check",
                    "repository-policy",
                    "--pr-event",
                    cwd=ROOT,
                    env=env,
                    use_locked_dependencies=True,
                )
                self.assertEqual(
                    (harness.returncode, harness.stdout, harness.stderr),
                    (exit_code, stdout, guidance if exit_code else ""),
                )

    def test_manifest_lint_validates_guide_and_remediation_pairings(self) -> None:
        valid = self.python("-m", "harness", "lint", cwd=ROOT, use_locked_dependencies=True)
        self.assertEqual(valid.returncode, 0, valid.stderr)

        path = self.checkout / "harness/manifest.toml"
        path.write_text(
            path.read_text(encoding="utf-8")
            .replace("docs/development/harness.md#check-contracts", "docs/missing.md", 1)
            .replace("harness/README.md#repair-markdown-links", "harness/README.md#missing")
            .replace('remediation = "harness/README.md#repair-repository-policy-violations"', ""),
            encoding="utf-8",
        )
        (self.checkout / "harness/README.md").write_text("# Harness\n", encoding="utf-8")
        invalid = self.python("-m", "harness", "lint", use_locked_dependencies=True)
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn("markdown-links: guide: missing file 'docs/missing.md'", invalid.stderr)
        self.assertIn(
            "markdown-links: remediation: missing heading in 'harness/README.md#missing'",
            invalid.stderr,
        )
        self.assertIn("repository-policy: remediation: missing reference", invalid.stderr)

    def test_builtin_check_ids_cannot_dispatch_the_other_check(self) -> None:
        path = self.checkout / "harness/manifest.toml"
        manifest = path.read_text(encoding="utf-8")
        for check_id, module, other_module in (
            ("markdown-links", "harness.check_docs", "harness.repository_policy"),
            ("repository-policy", "harness.repository_policy", "harness.check_docs"),
        ):
            path.write_text(
                manifest.replace(f'dispatch = "{module}"', f'dispatch = "{other_module}"'),
                encoding="utf-8",
            )
            for arguments in (("lint",), ("check", check_id)):
                with self.subTest(check_id=check_id, arguments=arguments):
                    invalid = self.python("-m", "harness", *arguments)
                    self.assertEqual(invalid.returncode, 1, invalid.stderr)
                    self.assertIn(f"{check_id}: dispatch: expected {module!r}", invalid.stderr)
                    self.assertEqual(invalid.stdout, "")

    def test_manifest_requires_both_legacy_adapters_to_point_to_their_checks(self) -> None:
        path = self.checkout / "harness/manifest.toml"
        manifest = path.read_text(encoding="utf-8")
        for shim, check_id, other_check in (
            ("scripts/check_docs.py", "markdown-links", "repository-policy"),
            ("scripts/repository_policy.py", "repository-policy", "markdown-links"),
        ):
            section = manifest[manifest.index(f'[compatibility."{shim}"]') :].split("\n\n", 1)[0]
            for replacement in (
                "",
                section.replace(f'check = "{check_id}"', f'check = "{other_check}"'),
            ):
                path.write_text(manifest.replace(section, replacement), encoding="utf-8")
                for arguments in (("lint",), ("check", "markdown-links")):
                    with self.subTest(shim=shim, missing=not replacement, arguments=arguments):
                        invalid = self.python("-m", "harness", *arguments)
                        self.assertEqual(invalid.returncode, 1, invalid.stderr)
                        self.assertIn(f"{shim}: compatibility:", invalid.stderr)
                        self.assertIn(f"expected an adapter for {check_id!r}", invalid.stderr)
                        self.assertEqual(invalid.stdout, "")

    def test_manifest_lint_reports_a_malformed_reference_without_a_traceback(self) -> None:
        path = self.checkout / "harness/manifest.toml"
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "docs/development/harness.md#check-contracts", r"docs/bad\u0000.md", 1
            ),
            encoding="utf-8",
        )

        invalid = self.python("-m", "harness", "lint")
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn(r"markdown-links: guide: invalid path 'docs/bad\x00.md'", invalid.stderr)
        self.assertNotIn("Traceback", invalid.stderr)

    def test_cli_subprocess_isolated_from_ambient_python_settings(self) -> None:
        path = self.checkout / "harness/manifest.toml"
        path.write_text(
            path.read_text(encoding="utf-8").replace("Validate local", "Vérifier les"),
            encoding="utf-8",
        )
        env = {
            **os.environ,
            "LC_ALL": "C",
            "PYTHONHOME": str(self.checkout / "nonexistent"),
            "PYTHONIOENCODING": "ascii",
        }

        explained = self.python("-m", "harness", "explain", "markdown-links", env=env)
        self.assertEqual(explained.returncode, 0, explained.stderr)
        self.assertIn("Vérifier les", explained.stdout)
