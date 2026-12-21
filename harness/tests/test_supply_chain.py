"""Qualify the pinned export and hash preflight without advisory access."""

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]


def _preflight(text: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "harness", "check-export"],
        cwd=ROOT,
        input=text,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


@pytest.fixture(scope="module")
def full_export() -> str:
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
    return result.stdout


def test_export_covers_every_locked_release_and_artifact(full_export: str) -> None:
    checked = _preflight(full_export)
    assert checked.returncode == 0, checked.stderr
    pins = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    lines = full_export.splitlines()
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
            assert f"--hash={artifact['hash']}" in full_export


@pytest.mark.parametrize("text", ["", "# no pins", "invalid == !", "--no-index"])
def test_empty_or_invalid_export_is_rejected(text: str) -> None:
    assert _preflight(text).returncode == 1


def test_valid_but_partial_export_cannot_pass() -> None:
    pins = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    pin = next(item for item in pins if item["name"] == "pip-requirements-parser")
    hashes = [item["hash"] for item in [pin["sdist"], *pin["wheels"]]]
    partial = f"{pin['name']}=={pin['version']} " + " ".join(f"--hash={h}" for h in hashes)
    assert _preflight(partial).returncode == 1


def test_hashes_cannot_be_reassigned_between_releases(full_export: str) -> None:
    packages = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    first, second = [p["sdist"]["hash"] for p in packages if "sdist" in p][:2]
    swapped = full_export.replace(first, "SWAP").replace(second, first).replace("SWAP", second)
    assert swapped != full_export
    assert _preflight(swapped).returncode == 1


@pytest.mark.parametrize("marker", ["", "; sys_platform == 'win32'"])
def test_missing_hash_is_rejected_even_for_an_inactive_marker(marker: str) -> None:
    result = _preflight(f"colorama==0.4.6{marker}\n")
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


def test_conflicting_active_versions_cannot_share_a_name(tmp_path: Path) -> None:
    from harness.locked_export import check_export

    lock = tmp_path / "uv.lock"
    export = tmp_path / "requirements.txt"
    digest = "sha256:" + "a" * 64
    lock.write_text(
        "".join(
            '[[package]]\nname="demo"\n'
            f'version="{version}"\n'
            'source={registry="https://example.invalid"}\n'
            f'sdist={{hash="{digest}"}}\n'
            for version in (1, 2)
        )
    )
    for marker, expected in (("", 1), (" ; python_version < '2'", 0)):
        export.write_text(f"demo==1 --hash={digest}\ndemo==2{marker} --hash={digest}\n")
        assert check_export(lock, export) == expected
