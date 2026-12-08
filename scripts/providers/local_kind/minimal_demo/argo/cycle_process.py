"""Run and reap only the original provider commands owned by the cycle."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import sysconfig
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from .....local_kind import ROOT
from .....runtime import diagnostics as failure
from .....runtime.processes import checked_output, terminate
from .. import preparation

OUTPUT_BYTES = 64 * 1024
STOP_SECONDS = 15
CHILD = Path(__file__).with_name("_cycle_child.py")


def native_command(artifact: str, module: str, guard: dict, args: list[str]) -> list[str]:
    """Use isolated Python and the locked dependencies already in scope."""
    return [
        sys.executable,
        "-I",
        "-S",
        "-B",
        "-c",
        "import runpy, sys; raise SystemExit(runpy.run_path(sys.argv.pop(1))['main']())",
        str(CHILD),
        sysconfig.get_path("purelib"),
        sysconfig.get_path("platlib"),
        module,
        artifact,
        json.dumps(guard, separators=(",", ":")),
        *args,
    ]


@contextmanager
def reviewed_source(checkout: Path, selection: dict, attempt: Path) -> Iterator[Path]:
    """Materialize the exact Git tree without running from the user's tree."""
    git_env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
    }
    git = [
        "git",
        "--no-optional-locks",
        "-c",
        "protocol.allow=never",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
    ]
    with tempfile.TemporaryDirectory(prefix="cycle-provider-", dir=attempt) as directory:
        source = Path(directory) / "provider"
        checked_output(
            [
                *git,
                "-c",
                "protocol.file.allow=always",
                "clone",
                "--shared",
                "--no-checkout",
                "--template=",
                str(checkout),
                str(source),
            ],
            checkout,
            env=git_env,
            timeout=15,
            limit=4096,
        )
        checked_output(
            [*git, "checkout", "--detach", selection["providerRevision"]],
            source,
            env=git_env,
            timeout=15,
            limit=4096,
        )
        preparation.reviewed_checkout(source, selection)
        if (source / "uv.lock").read_bytes() != (ROOT / "uv.lock").read_bytes():
            raise failure.IdentityMismatch("Provider and coordinator dependency locks differ")
        checked_output(
            native_command(selection["artifactDigest"], "minimal_bootstrap", {}, []),
            source,
            env=git_env,
            timeout=15,
            limit=4096,
        )
        yield source


class Child:
    """Read bounded stdout without blocking the collector supervisor."""

    def __init__(self, process: subprocess.Popen[bytes], timeout: int) -> None:
        self.process = process
        self.deadline = time.monotonic() + timeout
        self.output = bytearray()
        assert process.stdout is not None
        self.fd = process.stdout.fileno()
        os.set_blocking(self.fd, False)

    def poll(self) -> tuple[int, dict] | None:
        """Read the child's final result or enforce its independent deadline."""
        while True:
            try:
                chunk = os.read(self.fd, min(4096, OUTPUT_BYTES + 1 - len(self.output)))
            except BlockingIOError:
                break
            if not chunk:
                break
            self.output.extend(chunk)
            if len(self.output) > OUTPUT_BYTES:
                raise ValueError("Native result exceeds the output bound")
        code = self.process.poll()
        if code is None:
            if time.monotonic() >= self.deadline:
                raise TimeoutError("Native operation deadline exhausted")
            return None
        try:
            result = json.loads(self.output)
        except (UnicodeDecodeError, json.JSONDecodeError):
            result = {}
        return code, result if isinstance(result, dict) else {}


@contextmanager
def launch(
    source: Path,
    artifact: str,
    module: str,
    args: list[str],
    timeout: int,
    *,
    guard: dict | None = None,
) -> Iterator[Child]:
    """Use a private process group with bounded native cancellation and reap."""
    excluded = ("GIT_", "PYTHON")
    env = {key: value for key, value in os.environ.items() if not key.startswith(excluded)}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_NO_OPTIONAL_LOCKS="1")
    with subprocess.Popen(
        native_command(artifact, module, guard or {}, args),
        cwd=source,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        try:
            yield Child(process, timeout)
        finally:
            if process.poll() is None:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=STOP_SECONDS)
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    terminate(process)


def check_result(result: tuple[int, dict], phase: str, *, accepted: tuple[int, ...] = (0,)) -> dict:
    """Preserve safe native failure categories and hold back child output."""
    code, report = result
    if code not in accepted:
        diagnostic = report.get("failure")
        category = diagnostic.get("category") if isinstance(diagnostic, dict) else None
        if category not in {"timeout", "cancelled", "identity-mismatch"}:
            category = "native-operation-failed"
        raise failure.Failure({"category": category, "phase": phase, "exitCode": code})
    return report
