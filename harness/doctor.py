"""Diagnose verification prerequisites before bootstrap."""

import json
import os
import re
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


def _renderer(kubectl: str, embedded: str) -> bool:
    output = _probe("kubectl", "version", "--client", "-o", "json")
    try:
        version = json.loads(output)
        client = version["clientVersion"]["gitVersion"]
        kustomize = version["kustomizeVersion"]
    except (ValueError, KeyError, TypeError):
        print(f"kubectl {kubectl} with Kustomize {embedded} required, found {output}")
        return False
    client_ok = _check("kubectl", kubectl, client)
    return _check("Kustomize", embedded, kustomize) and client_ok


def tool_versions(root: Path) -> dict[str, str]:
    """Read the clone-time requirements without importing project dependencies."""
    with (root / "pyproject.toml").open("rb") as project:
        tools = tomllib.load(project)["tool"]
    uv = tools["uv"]["required-version"]
    if not isinstance(uv, str) or not re.fullmatch(r"==[0-9]+[.][0-9]+[.][0-9]+", uv):
        raise ValueError("tool.uv.required-version must be an exact pin")
    pins = {"python": (root / ".python-version").read_text().strip(), "uv": uv[2:]}
    if not re.fullmatch(r"[0-9]+[.][0-9]+", pins["python"]):
        raise ValueError("expected Python major.minor")
    for tool in ("helm", "kubectl", "kustomize"):
        version = tools["harness"]["renderers"][tool]
        if not re.fullmatch(r"v[0-9]+[.][0-9]+[.][0-9]+", version):
            raise ValueError(f"invalid {tool} pin")
        pins[tool] = version
    return pins


def run_doctor() -> int:
    """Report all prerequisite failures without syncing the project."""
    try:
        pins = tool_versions(ROOT)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Check .python-version and pyproject.toml tool pins: {error}")
        return 1
    python = pins["python"]
    git = _probe("git", "--version")
    git_ok = git.startswith("git version ")
    print(git if git_ok else f"Git required, found {git}")
    uv = _probe("uv", "--version").partition(" (")[0].removeprefix("uv ")
    uv_ok = _check("uv", pins["uv"], uv)
    helm_ok = _check("Helm", pins["helm"], _probe("helm", "version", "--template", "{{.Version}}"))
    renderer_ok = _renderer(pins["kubectl"], pins["kustomize"])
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
