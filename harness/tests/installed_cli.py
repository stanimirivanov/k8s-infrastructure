"""Exercise the installed console script and module outside the checkout."""

import json
import os
import subprocess
from pathlib import Path


def check_cli(environment: Path, reviewed: Path, caller: Path) -> None:
    """Compare the real checkout route with the two installed invocations."""
    python = environment / "bin/python"
    command = environment / "bin/k8s-infrastructure"
    module = [python, "-I", "-B", "-m", "k8s_infrastructure_provider"]
    legacy = [
        python,
        "-I",
        "-B",
        "-c",
        "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); "
        "runpy.run_module('scripts.iac_pilot', run_name='__main__', alter_sys=True)",
        reviewed,
    ]

    def run(*args: str | Path) -> tuple[int, bytes, bytes]:
        with (caller / "job.json").open("rb") as stream:
            result = subprocess.run(
                args,
                cwd=caller,
                stdin=stream,
                timeout=10,
                capture_output=True,
                check=False,
                env={"PATH": os.defpath, "HOME": str(caller), "PYTHONDONTWRITEBYTECODE": "1"},
            )
            assert stream.tell() == 0
        return result.returncode, result.stdout, result.stderr

    discovery = run(command)
    check_disposable(command, caller)
    assert discovery == run(*module, "--help") == run(command, "-h")
    assert discovery[0] == 0 and b"preview" in discovery[1] and not discovery[2]
    for args in (
        ["preflight"],
        ["bootstrap", "--profile", "retained-434", "--expected-cluster-uid", "saved"],
        ["apply-create", "--plan-sha256", "a" * 64],
        ["plan-destroy", "--profile", "retained-434"],
    ):
        expected = run(*legacy, *args)
        assert expected[0] == int(args[0] == "plan-destroy"), expected
        assert run(command, "preview", *args) == run(*module, "preview", *args) == expected
    repeated = ["observe", "--profile=retained-434", "--profile", "pilot"]
    status, output, error = run(*legacy, *repeated)
    assert status == 2 and not output and b"only once" in error
    for args in (
        ["preview", *repeated],
        ["plan", "--provider=one", "fixture/sandbox", "env", "--provider", "two"],
    ):
        status, output, error = run(command, *args)
        assert (status, output, error) == run(*module, *args)
        assert status == 2 and not output and b"only once" in error
    for args in ([], ["observe", "--execute"], ["prefligt"], ["observe", "--profile"]):
        status, output, error = run(command, "preview", *args)
        assert status == 2 and not output and b"error:" in error


def _selection(caller: Path) -> tuple[Path, str]:
    root = caller / "private sandbox"
    root.mkdir(mode=0o700)
    selection = root / "selection.toml"
    content = """version = 1
profile = "isolated-network-local"
consumer = "sandbox"
docker_context = "default"
https_port = 18443
"""
    selection.write_text(content)
    selection.chmod(0o600)
    return selection, content


def check_disposable(command: Path, caller: Path) -> None:
    """Use a fresh process, working directory and environment for each selection."""
    selection, content = _selection(caller)
    root = selection.parent
    traps = _native_traps(caller)

    def invoke(cwd: Path, *args: str | Path) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [command, "disposable", *args],
            cwd=cwd,
            env={"HOME": str(caller), "PATH": str(traps), "PYTHONDONTWRITEBYTECODE": "1"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=False,
        )

    assert b"selection" in invoke(caller, "--help").stdout
    first = invoke(caller, "preview", selection)
    second = invoke(root, "preview", selection)
    assert first.returncode == second.returncode == 0
    assert first.stdout == second.stdout and not first.stderr and not second.stderr
    result = json.loads(first.stdout)
    assert result["cluster"] == "sandbox-local" and result["execution"] == "not-performed"
    assert invoke(caller, "preview", selection, "--execute").returncode == 2
    for invalid in (content.replace("version = 1", "version = 0"), content + 'consumer = "other"'):
        selection.write_text(invalid)
        refusal = invoke(root, "preview", selection)
        assert refusal.returncode == 1 and not refusal.stdout and b"selection" in refusal.stderr
    assert not (caller / "native-called").exists()
    selection.write_text(content)
    assert invoke(root, "stage", selection, caller).returncode == 2
    assert invoke(root, "stage", selection, caller, "--execute").returncode == 1
    assert not (caller / "native-called").exists()
    blocked = invoke(root, "preflight", selection, caller)
    assert blocked.returncode == 1 and not blocked.stderr
    report = json.loads(blocked.stdout)
    assert report["execution"] == "not-performed"
    assert {"docker", "kind", "context", "helm", "kubectl", "network", "database"} <= set(
        report["blockers"]
    )
    assert (caller / "native-called").is_file()
    assert list(root.iterdir()) == [selection]


def _native_traps(caller: Path) -> Path:
    traps = caller / "native"
    traps.mkdir()
    for tool in ("docker", "kind", "kubectl", "helm", "git", "tofu"):
        trap = traps / tool
        trap.write_text('#!/bin/sh\n: > "$HOME/native-called"\nexit 99\n')
        trap.chmod(0o700)

    return traps
