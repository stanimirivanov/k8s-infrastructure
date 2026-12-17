"""Diagnose verification prerequisites before bootstrap."""

import json
import os
import subprocess
import tomllib
from pathlib import Path

from .native import run_tool

ROOT = Path(__file__).resolve().parents[1]


def _probe(*command: str) -> str:
    try:
        result = run_tool(
            list(command), ROOT, timeout=10, env={**os.environ, "KUBECONFIG": os.devnull}
        )
    except FileNotFoundError:
        return "missing from PATH"
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable or timed out"
    if result.returncode:
        return "version check failed"
    return result.stdout.decode(errors="replace").strip()


def _check(label: str, expected: str, actual: str) -> bool:
    if actual == expected:
        print(f"{label} {expected}")
        return True
    print(f"{label} {expected} required, found {actual}")
    return False


def _renderer() -> bool:
    output = _probe("kubectl", "version", "--client", "-o", "json")
    try:
        version = json.loads(output)
        client = version["clientVersion"]["gitVersion"]
        kustomize = version["kustomizeVersion"]
    except (ValueError, KeyError, TypeError):
        print(f"kubectl v1.35.0 with Kustomize v5.7.1 required, found {output}")
        return False
    client_ok = _check("kubectl", "v1.35.0", client)
    return _check("Kustomize", "v5.7.1", kustomize) and client_ok


def run_doctor() -> int:
    """Report all prerequisite failures without syncing the project."""
    with (ROOT / "pyproject.toml").open("rb") as project:
        pin = tomllib.load(project)["tool"]["uv"]["required-version"].removeprefix("==")
    python = (ROOT / ".python-version").read_text().strip()
    git = _probe("git", "--version")
    git_ok = git.startswith("git version ")
    print(git if git_ok else f"Git required, found {git}")
    uv = _probe("uv", "--version").partition(" (")[0].removeprefix("uv ")
    uv_ok = _check("uv", pin, uv)
    helm_ok = _check("Helm", "v4.1.4", _probe("helm", "version", "--template", "{{.Version}}"))
    renderer_ok = _renderer()
    python_ok = False
    if uv_ok:
        selected = _probe(
            "uv", "python", "find", "--offline", "--no-python-downloads", "--show-version"
        )
        python_ok = selected.startswith(python + ".")
        if python_ok:
            print(f"Python {selected}")
        else:
            print(f"Python {python} required, found {selected}. Run uv python install {python}")
    else:
        print(f"Python {python} selection pending a matching uv")
    if not (git_ok and uv_ok and helm_ok and renderer_ok and python_ok):
        print("See README.md under Development for local setup.")
        return 1
    return 0
