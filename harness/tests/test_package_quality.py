"""Prove the offline package rules against disposable regressions."""

import os
import shutil
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
PROVIDER = "k8s_infrastructure_provider"
QUALIFICATION = "k8s_infrastructure_qualification"


class PackageQualityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for name in ("Makefile", "pyproject.toml", "uv.lock", ".python-version"):
            shutil.copyfile(ROOT / name, self.root / name)
        self.src = self.root / "src"
        shutil.copytree(
            ROOT / "src", self.src, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info")
        )

    def run_tool(self, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            cwd=cwd,
            env=os.environ | {"UV_PROJECT_ENVIRONMENT": sys.prefix, "UV_OFFLINE": "1"},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def test_quality_settings_have_no_bypass_or_second_type_lane(self) -> None:
        tools = tomllib.loads((self.root / "pyproject.toml").read_text())["tool"]
        self.assertEqual(tools["ty"]["src"], {"include": ["harness", "scripts", "tests"]})
        self.assertTrue(tools["mypy"]["strict"])
        self.assertFalse(tools["mypy"].keys() - {"python_version", "strict", "enable_error_code"})
        ruff = tools["ruff"]
        for section in (ruff, ruff["lint"], ruff.get("format", {})):
            self.assertFalse({key for key in section if "ignore" in key or "exclude" in key})
        for contract in tools["importlinter"]["contracts"]:
            self.assertNotIn("ignore_imports", contract)
            self.assertFalse(contract.get("allow_indirect_imports"))

    def test_installed_boundaries_reject_forbidden_edges(self) -> None:
        def check() -> subprocess.CompletedProcess[str]:
            return self.run_tool(
                str(Path(sys.executable).with_name("lint-imports")),
                "--no-cache",
                "--no-logo",
                str(self.root / "pyproject.toml"),
                cwd=self.src,
            )

        for module, dependency in (
            (f"../{QUALIFICATION}/_jobs", f"{QUALIFICATION}.registered_audit._source"),
            (f"../{QUALIFICATION}/registered_audit/_projection", "pathlib"),
            (f"../{QUALIFICATION}/registered_audit/_witness", "subprocess"),
            ("assets/_workers", f"{PROVIDER}.configuration._validation"),
            ("transition/_review", "socket"),
            ("assets/_workers", f"{PROVIDER}.transition._operations"),
            (f"../{QUALIFICATION}/transition/_drill", "subprocess"),
            (f"../{QUALIFICATION}/_jobs", f"{QUALIFICATION}.transition._drill"),
            ("capacity/_foundation", "subprocess"),
            ("capacity/_policy", "socket"),
            (f"../{QUALIFICATION}/capacity/_scheduler", "subprocess"),
            (f"../{QUALIFICATION}/_jobs", f"{QUALIFICATION}.capacity._scheduler"),
            ("assets/_workers", f"{PROVIDER}.capacity._foundation"),
            ("resource_peaks/_summary", "subprocess"),
            ("assets/_workers", f"{PROVIDER}.resource_peaks._native"),
            ("image_staging/_policy", "subprocess"),
            ("assets/_workers", f"{PROVIDER}.image_staging._native"),
            ("network/_resources", "subprocess"),
            ("minimal_network/_pods", "subprocess"),
            (f"../{QUALIFICATION}/_jobs", f"{QUALIFICATION}.argo_cycle._process"),
            (f"../{QUALIFICATION}/argo_cycle/_window", "subprocess"),
            ("minimal_argo/_inventory", "subprocess"),
            ("assets/_workers", f"{PROVIDER}.minimal_argo._controllers"),
            (f"../{QUALIFICATION}/minimal_argo/_evidence", "subprocess"),
            (f"../{QUALIFICATION}/_jobs", f"{QUALIFICATION}.minimal_argo._cycle"),
            ("minimal_database/_resources", "subprocess"),
            ("assets/_workers", f"{PROVIDER}.minimal_database._controllers"),
            ("assets/_workers", f"{PROVIDER}.minimal_network._inventory"),
            ("assets/_workers", f"{PROVIDER}.network._operations"),
            (f"../{QUALIFICATION}/network/_fixtures", "socket"),
            (f"../{QUALIFICATION}/_jobs", f"{QUALIFICATION}.network._checks"),
            ("delegated_argo/_policy", "socket"),
            ("assets/_workers", f"{PROVIDER}.delegated_argo._operations"),
            (f"../{QUALIFICATION}/delegated_argo/_checks", "subprocess"),
            (f"../{QUALIFICATION}/_jobs", f"{QUALIFICATION}.delegated_argo._checks"),
            ("database/_pins", "socket"),
            ("assets/_workers", f"{PROVIDER}.database._operations"),
            ("assets/_workers", f"{PROVIDER}.database._checkout"),
            (f"../{QUALIFICATION}/database/_checkout", "subprocess"),
            (f"../{QUALIFICATION}/database/_probes", "subprocess"),
            (f"../{QUALIFICATION}/_jobs", f"{QUALIFICATION}.database._retention"),
            ("_objects", "subprocess"),
            ("registered/_policy", "subprocess"),
            ("registered/_plan_policy", "subprocess"),
            ("assets/_workers", f"{PROVIDER}.registered._registry"),
            ("_kubectl", "subprocess"),
            ("_local_kind", "subprocess"),
            ("pilot/_plan", "subprocess"),
            ("pilot/_identity", "socket"),
            ("pilot/_runtime", f"{PROVIDER}.registered"),
            ("registered/_registry", f"{PROVIDER}.pilot"),
            ("assets/_workers", f"{PROVIDER}.pilot._state"),
            ("perfeng/_lifecycle", "subprocess"),
            ("assets/_workers", f"{PROVIDER}.perfeng._policy"),
            ("rollout/_summary", "subprocess"),
            ("host_admission/_policy", "subprocess"),
            ("host_admission/_request", "socket"),
            ("host_admission/_policy", f"{PROVIDER}.host_admission._observation"),
            ("assets/_workers", f"{PROVIDER}.host_admission._policy"),
            ("argo_workflows/_plan", "subprocess"),
            ("argo_workflows/_namespace", "socket"),
            ("assets/_workers", f"{PROVIDER}.argo_workflows._operator"),
            ("resource_metrics/_operations", "subprocess"),
            ("resource_metrics/_serving", "socket"),
            ("resource_metrics/_certificates", "subprocess"),
            ("assets/_workers", f"{PROVIDER}.resource_metrics._certificates"),
            ("argo_cd/_bootstrap", "subprocess"),
            ("argo_cd/_controllers", "socket"),
            ("pilot/_runtime", f"{PROVIDER}.argo_cd._selection"),
            ("assets/_workers", f"{PROVIDER}.rollout._summary"),
            ("assets/_workers", f"{PROVIDER}._local_kind"),
            ("_quantities", "socket"),
            ("assets/_workers", f"{PROVIDER}.runtime._processes"),
            ("declarations/_validation", "urllib.request"),
            ("sources/_archive", "socket"),
            ("_readiness", f"{PROVIDER}.assets._transport"),
            ("assets/_manifests", f"{PROVIDER}.declarations._validation"),
            ("assets/_workers", f"{PROVIDER}._objects"),
            ("assets/_workers", f"{PROVIDER}.sources._archive"),
            ("assets/_workflows", f"{PROVIDER}.assets._workers"),
            ("assets/_transport", f"{PROVIDER}.assets._compat"),
            ("assets/_database", QUALIFICATION),
            ("assets/_argo", "harness"),
            ("assets/_publisher", f"{PROVIDER}.assets._transport"),
        ):
            with self.subTest(module=module, dependency=dependency):
                path = self.src / PROVIDER / f"{module}.py"
                original = path.read_text()
                path.write_text(original + f"\nimport {dependency}\n")
                result = check()
                path.write_text(original)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("BROKEN", result.stdout)
        restored = check()
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)

    def test_strict_types_on_both_packages(self) -> None:
        # Type-check only the two bad fixture interfaces. Production code is
        # checked once, in the wheel.
        for package in (PROVIDER, QUALIFICATION):
            path = self.root / package
            path.mkdir()
            (path / "__init__.py").write_text("def untyped(value):\n    return value\n")
        result = self.run_tool(
            sys.executable,
            "-I",
            "-B",
            "-m",
            "mypy",
            "--config-file",
            "pyproject.toml",
            "--no-incremental",
            PROVIDER,
            QUALIFICATION,
            cwd=self.root,
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for package in (PROVIDER, QUALIFICATION):
            self.assertIn(f"{package}/__init__.py", result.stdout)
        self.assertEqual(result.stdout.count("[no-untyped-def]"), 2, result.stdout)

    def test_package_gate_refuses_complexity_and_blanket_suppressions(self) -> None:
        for name in ("scripts", "clusters"):
            (self.root / name).mkdir()
        path = self.src / PROVIDER / "_objects.py"
        original = path.read_text()
        header = '\n\ndef check(value: int) -> int:\n    """Check a fixture."""\n'
        for body, diagnostic in (
            ("    if value:\n        value += 1\n" * 10, "complex-structure"),
            ("    value += 1\n" * 30, "too-many-statements"),
            (
                "    if value:\n        value += 1\n"
                + "".join(
                    "    " * i + "if value:\n" + "    " * (i + 1) + "value += 1\n"
                    for i in range(1, 6)
                ),
                "CCR001 Cognitive complexity is too high (16 > 15)",
            ),
            ("    value+=1\n", "would be reformatted"),
            ("    value += 1  # noqa\n", "blanket-noqa"),
            ("    value += 1  # type: ignore\n", "blanket-type-ignore"),
        ):
            with self.subTest(diagnostic=diagnostic):
                path.write_text(original.rstrip() + "\n" + header + body + "    return value\n")
                result = self.run_tool("make", "package-check", cwd=self.root)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(diagnostic, result.stdout + result.stderr)
