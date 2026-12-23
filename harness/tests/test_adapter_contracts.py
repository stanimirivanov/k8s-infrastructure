"""Check the frozen Python boundary against disposable Git revisions."""

import subprocess
from os import environ

from harness.tests.checkout import HarnessCheckout


class AdapterContractTests(HarnessCheckout):
    def test_delegation_extraction_does_not_unfreeze_the_caller(self) -> None:
        path = self.checkout / "scripts/providers/local_kind/minimal_demo/delegation/cli.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def main(argv): return operate(argv)\n")
        self.commit_fixture()
        path.write_text("def main(argv): return retry(argv)\n")
        subprocess.run(["git", "add", str(path)], cwd=self.checkout, check=True, timeout=5)
        path.write_text("def main(argv): return other(argv)\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("cli.py: staged frozen migration implementation", result.stderr)
        self.assertIn("cli.py: frozen migration implementation", result.stderr)

    def test_adapter_refuses_policy_hidden_inside_a_reviewed_function(self) -> None:
        legacy = self.checkout / "scripts/library.py"
        legacy.write_text("def existing(value): return value\n")
        self.commit_fixture()
        legacy.write_text("def existing(value): return value if allowed(value) else retry()\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("library.py: frozen migration implementation", result.stderr)

    def test_refactor_compares_non_runnable_legacy_logic_to_the_base(self) -> None:
        legacy = self.checkout / "scripts/library.py"
        legacy.write_text("def existing():\n    return 1\n")
        tests = self.checkout / "tests"
        tests.mkdir()
        self.commit_fixture()
        extra = self.checkout / "scripts/transport.py"
        extra.write_text("def fetch(): pass\n")
        legacy.write_text("def existing(): return 1\ndef probe(): pass\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("library.py: frozen migration implementation", result.stderr)
        self.assertIn("transport.py: new legacy Python module", result.stderr)

        legacy.write_text("def existing():\n    check()\n    return 1\n")
        result = self.harness("check", "script-sprawl")
        self.assertIn("library.py: frozen migration implementation", result.stderr)
        extra.rename(self.checkout / "tests/test_transport.py")
        legacy.write_text("from k8s_infrastructure_provider import existing\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 0, result.stderr)
        missing = self.harness(
            "check", "script-sprawl", env={**environ, "REFACTOR_BASE": "missing"}
        )
        self.assertEqual(missing.returncode, 2, missing.stderr)

    def test_adapter_checks_the_index_even_when_the_working_copy_is_restored(self) -> None:
        worker = self.checkout / "scripts/bounded_docker.py"
        original = "from .providers.local_kind.minimal_demo import docker as _implementation\n"
        worker.write_text(original)
        self.commit_fixture()
        worker.write_text(original + "supervise(_implementation)\n")
        added = self.checkout / "scripts/extra.py"
        added.write_text("import sys\n")
        subprocess.run(["git", "add", "scripts"], cwd=self.checkout, check=True, timeout=5)
        worker.write_text(original)
        added.unlink()
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("bounded_docker.py: staged frozen worker", result.stderr)
        self.assertIn("extra.py: staged new legacy Python module", result.stderr)

    def test_adapter_freezes_forwarding_dependencies_and_command_dispatch(self) -> None:
        library = self.checkout / "scripts/library.py"
        command = self.checkout / "scripts/configuration_check.py"
        library.write_text("from src.k8s_infrastructure_provider import run\n")
        command.write_text("from .verification.configuration import main\n")
        self.commit_fixture()
        library.write_text("from subprocess import run\n")
        command.write_text("from .verification.configuration import main\nmain()\n")
        result = self.harness("check", "script-sprawl")
        self.assertIn("library.py: frozen import-only adapter", result.stderr)
        self.assertIn("configuration_check.py: frozen verification", result.stderr)

    def test_extraction_preserves_a_public_name_and_allows_package_decomposition(self) -> None:
        legacy = self.checkout / "scripts/library.py"
        legacy.write_text("def existing(value): return value + 1\n")
        self.commit_fixture()
        package = self.checkout / "src/k8s_infrastructure_provider"
        package.mkdir(parents=True)
        (package / "_policy.py").write_text(
            "def increment(value): return value + 1\ndef existing(value): return increment(value)\n"
        )
        (package / "__init__.py").write_text(
            'from ._policy import existing\n__all__ = ["existing"]\n'
        )
        legacy.write_text("from src.k8s_infrastructure_provider import existing\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 0, result.stderr)
        for target in ("_policy import existing", "api import main as existing", "api import *"):
            legacy.write_text(f"from src.k8s_infrastructure_provider.{target}\n")
            self.assertEqual(self.harness("check", "script-sprawl").returncode, 1)

    def test_manifest_edit_cannot_reclassify_a_frozen_worker_as_an_extraction(self) -> None:
        worker = (
            self.checkout / "scripts/providers/local_kind/minimal_demo/delegation/storage_worker.py"
        )
        worker.parent.mkdir(parents=True)
        worker.write_text("def run(): return 0\n")
        self.commit_fixture()
        manifest = self.checkout / "harness/manifest.toml"
        manifest.write_text(
            manifest.read_text().replace(
                '"scripts/providers/local_kind/minimal_demo/delegation/storage_worker.py" = "worker"',
                "",
            )
        )
        worker.write_text("from src.k8s_infrastructure_provider import run\n")
        result = self.harness("check", "script-sprawl")
        self.assertIn("storage_worker.py: frozen worker", result.stderr)

    def test_import_only_adapter_can_split_the_same_ordered_dependencies(self) -> None:
        library = self.checkout / "scripts/library.py"
        library.write_text("from src.k8s_infrastructure_provider import contains, reference\n")
        self.commit_fixture()
        library.write_text(
            "from src.k8s_infrastructure_provider import contains\n"
            "from src.k8s_infrastructure_provider import reference\n"
        )
        subprocess.run(["git", "add", "scripts"], cwd=self.checkout, check=True, timeout=5)
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 0, result.stderr)
        library.write_text(
            "from src.k8s_infrastructure_provider import contains\n"
            "from src.k8s_infrastructure_provider import reference as supervise\n"
        )
        self.assertEqual(self.harness("check", "script-sprawl").returncode, 1)

    def test_incomplete_base_cannot_grant_a_role_change(self) -> None:
        manifest = self.checkout / "harness/manifest.toml"
        original = manifest.read_bytes()
        manifest.write_text("[inventory]\n")
        self.commit_fixture()
        manifest.write_bytes(original)
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("reviewed adapter roles", result.stderr)
