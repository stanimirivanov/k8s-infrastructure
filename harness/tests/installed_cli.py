"""Exercise the installed console script and module outside the checkout."""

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
    for args in ([], ["observe", "--execute"], ["prefligt"], ["observe", "--profile"]):
        status, output, error = run(command, "preview", *args)
        assert status == 2 and not output and b"error:" in error
