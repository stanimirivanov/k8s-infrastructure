"""Replay the disposable setup with staged dependencies and no live inputs."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def run(cwd: Path, *args: str, install: Path | None = None) -> str:
    """Run fixed commands without inheriting an active project or user credentials."""
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(cwd.parent / "home"),
        "UV_CACHE_DIR": subprocess.check_output(
            ["uv", "cache", "dir"], text=True, timeout=10
        ).strip(),
        "UV_OFFLINE": "1",
        "UV_PYTHON": sys.executable,
        "UV_PYTHON_DOWNLOADS": "never",
        "KUBECONFIG": os.devnull,
        "DOCKER_HOST": "unix:///nonexistent",
    }
    if install is not None:
        env["UV_PROJECT_ENVIRONMENT"] = str(install)
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.integration
def test_disposable_setup_survives_repeat_bootstrap(tmp_path: Path) -> None:
    project = tmp_path / "checkout"
    project.mkdir()
    caller = tmp_path / "caller"
    caller.mkdir()
    for name in ("Makefile", "pyproject.toml", "uv.lock", ".python-version", "README.md"):
        shutil.copyfile(ROOT / name, project / name)
    for name in ("src", "scripts", "clusters/local-kind/isolated-network-local"):
        shutil.copytree(
            ROOT / name, project / name, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info")
        )

    run(project, "make", "bootstrap")
    operator = project / ".local/operator"
    run(project, "uv", "sync", "--locked", "--no-dev", "--extra", "tls", install=operator)
    command = str(operator / "bin/k8s-infrastructure")
    before = run(caller, command, "preview", "preflight")
    assert "perfeng-iac-pilot-74" in before
    run(project, "make", "bootstrap")
    assert Path(command).is_file(), "Repeated checkout bootstrap removed the operator command"
    assert run(caller, command, "preview", "preflight") == before

    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    for module, action in (("consumer_kind", "up"), ("database", "apply")):
        preview = run(
            project,
            "uv",
            "run",
            "--locked",
            "--offline",
            "--no-sync",
            "python",
            "-m",
            f"scripts.{module}",
            action,
            "--profile",
            "isolated-network-local",
            "--consumer",
            "sandbox",
            "--docker-context",
            "default",
            "--state-root",
            str(state),
            "--https-port",
            "18443",
        )
        result = json.loads(preview)
        assert result["execution"] == "not-performed"
        assert result["action"] == action
        assert result["cluster"] == "sandbox-local"
        assert result["context"] == "kind-sandbox-local"
        assert result["dockerContext"] == "default"
        assert not list(state.iterdir())
