"""Qualify the pinned export and pip-audit parser without advisory access."""

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]


def test_export_covers_every_locked_release_and_artifact() -> None:
    result = subprocess.run(
        [
            "uv",
            "export",
            "--locked",
            "--offline",
            "--all-groups",
            "--all-extras",
            "--no-emit-project",
            "--no-header",
            "--quiet",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    pins = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    lines = result.stdout.splitlines()
    assert not any(line.startswith("k8s-infrastructure==") for line in lines)
    assert sum(not line.startswith((" ", "#")) for line in lines) == len(pins) - 1
    for pin in pins:
        if pin["name"] == "k8s-infrastructure":
            continue
        assert any(line.startswith(f"{pin['name']}=={pin['version']} ") for line in lines)
        artifacts = [*pin.get("wheels", [])]
        if "sdist" in pin:
            artifacts.append(pin["sdist"])
        assert artifacts, pin["name"]
        for artifact in artifacts:
            assert artifact["hash"].startswith("sha256:")
            assert f"--hash={artifact['hash']}" in result.stdout


@pytest.mark.parametrize("marker", ["", "; sys_platform == 'win32'"])
def test_missing_hash_is_rejected_even_for_an_inactive_marker(marker: str) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip_audit",
            "--dry-run",
            "--require-hashes",
            "--disable-pip",
            "-r",
            "/dev/stdin",
        ],
        input=f"colorama==0.4.6{marker}\n",
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode != 0
    assert "does not contain a hash" in result.stderr


@pytest.mark.parametrize("missing", [False, True])
def test_real_supply_chain_refuses_lock_drift_before_export(tmp_path: Path, missing: bool) -> None:
    (tmp_path / "Makefile").write_bytes((ROOT / "Makefile").read_bytes())
    # A stale lock triggers re-resolution. Keep it independent of registry metadata.
    env = os.environ | {
        "UV_OFFLINE": "1",
        "UV_CACHE_DIR": str(tmp_path / "cache"),
        "UV_PYTHON": sys.executable,
    }
    project = tmp_path / "pyproject.toml"
    metadata = '[project]\nname = "lock-fixture"\nrequires-python = ">=3.12"\n'
    project.write_text(metadata + 'version = "1"\n')
    if not missing:
        subprocess.run(["uv", "lock"], cwd=tmp_path, env=env, timeout=30, check=True)
        project.write_text(metadata + 'version = "2"\n')
    result = subprocess.run(
        ["make", "supply-chain"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0
    assert "uv.lock" in result.stderr
    assert "uv audit" not in result.stdout
