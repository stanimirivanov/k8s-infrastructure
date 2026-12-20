import shutil
from pathlib import Path

from harness.tests.installed_cli import check_cli

from .environment import ROOT, InstallationCase
from .fixtures import stage_checkout
from .missing import check_missing
from .replays import reviewed_programs
from .shadow import REVIEWED_PROBE

INSTALLED_PERFENG = """
import sys
from pathlib import Path
from k8s_infrastructure_provider.perfeng import Lifecycle
from k8s_infrastructure_provider.runtime import CommandRunner

provider = sys.argv.pop(1)
sys.path.insert(0, provider)
from scripts.local_kind import NAME, NODE_IMAGE, COMMAND_TIMEOUT, ACTIONS
target = Lifecycle(Path(provider), NAME, NODE_IMAGE, CommandRunner(COMMAND_TIMEOUT))
raise SystemExit(target.main(actions=ACTIONS))
"""


class ReviewedCase(InstallationCase):
    def check_checkout_commands(
        self, environment: Path, reviewed: Path, installed_root: Path
    ) -> None:
        """Replay the original entrypoints with a competing provider in this test's venv."""
        stage_checkout(reviewed)
        for capability, programs in reviewed_programs().items():
            for index, replay in enumerate(programs, start=1):
                with self.subTest(capability=capability, variant=index):
                    self.command(
                        environment / "bin/python",
                        "-I",
                        "-B",
                        "-c",
                        replay,
                        reviewed,
                        cwd=self.caller,
                        environment=environment,
                    )
        # Run the same fakes against the installed API with only the four archive
        # literals as input. Import it before selecting the checkout.
        self.command(
            environment / "bin/python",
            "-B",
            "-c",
            "from tests.test_perfeng_discovery import DiscoveryTests; import unittest; "
            "DiscoveryTests.entry = " + repr(INSTALLED_PERFENG) + "; unittest.main()",
            cwd=reviewed,
            environment=environment,
        )
        installed = installed_root / "k8s_infrastructure_provider/assets/_workers.py"
        original = installed.rename(installed.with_suffix(".original"))
        try:
            installed.write_text('raise AssertionError("ambient worker selected")\n')
            self.command(
                environment / "bin/python",
                "-B",
                "-m",
                "unittest",
                "tests.test_perfeng_discovery",
                "tests.test_argocd_diagnostics",
                "tests.test_argocd",
                "tests.test_argocd_status",
                "tests.test_asset_downloads.AssetDownloadTests.test_legacy_asset_commands_refuse_changed_bytes_from_an_unrelated_directory",
                "tests.test_database_entrypoints.DatabaseWorkerTests.test_original_worker_uses_stdin_and_emits_only_asset_json",
                "tests.test_database_entrypoints.DatabaseWorkerTests.test_reported_timeout_survives_supervision",
                "tests.test_database_entrypoints.DatabaseWorkerTests.test_noisy_report_remains_generic",
                "tests.test_network_entrypoints.NetworkWorkerTests.test_original_worker_reads_supplied_bytes_and_returns_private_files",
                cwd=reviewed,
                environment=environment,
            )
        finally:
            original.replace(installed)

    def check_reviewed_transport(self, environment: Path, installed_root: Path) -> None:
        from src.k8s_infrastructure_provider.sources import source_paths

        reviewed = self.root / "reviewed"
        for name in source_paths(ROOT):
            destination = reviewed / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, destination)
        for path in ("charts/resource-metrics", "addons/resource-metrics"):
            shutil.copytree(ROOT / path, reviewed / path)
        check_cli(environment, reviewed, self.caller)
        self.check_checkout_commands(environment, reviewed, installed_root)
        transport = reviewed / "src/k8s_infrastructure_provider/assets/_transport.py"
        with transport.open("a", encoding="utf-8") as source:
            source.write(
                "\ndef fetch_assets(assets, *, limit):\n    return [b'reviewed revision']\n"
            )
        self.command(
            environment / "bin/python",
            "-I",
            "-B",
            "-c",
            REVIEWED_PROBE,
            reviewed,
            installed_root,
            cwd=self.caller,
            environment=environment,
        )
        check_missing(self, environment, reviewed)
