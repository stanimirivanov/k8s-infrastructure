"""Exercise the checkout import contracts against actual indirect dependencies."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.integration
def test_checkout_contracts_distinguish_replay_from_support(tmp_path: Path) -> None:
    for package in ("harness", "harness/tests", "tests", "scripts", "src"):
        directory = tmp_path / package
        directory.mkdir()
        (directory / "__init__.py").touch()
    shutil.copyfile(ROOT / "harness/imports.py", tmp_path / "harness/imports.py")
    (tmp_path / "harness/manifest.toml").write_text(
        '[inventory.python]\n"harness/tests/replay.py" = "installation-replay"\n'
    )
    (tmp_path / "tests/test_contract.py").touch()
    (tmp_path / "scripts/check_docs.py").write_text("import harness.imports\n")
    (tmp_path / "scripts/repository_policy.py").touch()
    (tmp_path / "harness/tests/replay.py").write_text("import tests.test_contract\n")

    def check():
        return subprocess.run(
            [
                Path(sys.executable).with_name("lint-imports"),
                "--no-cache",
                "--no-logo",
                ROOT / "harness/checkout.toml",
            ],
            cwd=tmp_path,
            timeout=15,
            capture_output=True,
            text=True,
            check=False,
        )

    clean = check()
    assert clean.returncode == 0, clean.stdout + clean.stderr
    (tmp_path / "tests/__init__.py").write_text("import tests.test_contract\n")
    (tmp_path / "scripts/adapter.py").write_text("import harness.imports\n")
    (tmp_path / "scripts/indirect.py").write_text("import scripts.check_docs\n")
    (tmp_path / "src/legacy.py").write_text("import test_contract\n")
    (tmp_path / "src/policy.py").write_text("import src.bridge\n")
    (tmp_path / "src/bridge.py").write_text("import harness.tests.replay\n")
    (tmp_path / "tests/helper.py").write_text("import harness.tests.replay\n")
    (tmp_path / "harness/tests/helper.py").write_text("import test_contract\n")
    (tmp_path / "scripts/safe.py").touch()
    (tmp_path / "src/reverse.py").write_text("import scripts.safe\n")
    broken = check()
    assert broken.returncode == 1
    for name in (
        "scripts.adapter",
        "scripts.indirect",
        "src.reverse",
        "src.legacy",
        "src.bridge",
        "tests -> tests.test_contract",
        "tests.helper",
        "harness.tests.helper",
        "tests.test_contract",
    ):
        assert name in broken.stdout, broken.stdout
