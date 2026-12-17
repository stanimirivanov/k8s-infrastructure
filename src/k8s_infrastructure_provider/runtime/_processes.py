"""Bound subprocess output and terminate groups owned by command adapters."""

from __future__ import annotations

import os
import selectors
import signal
import subprocess  # noqa: S404  Only explicit argument vectors, never shell commands.
from contextlib import suppress
from pathlib import Path
from time import monotonic


def checked_output(
    command: list[str], cwd: Path, *, env: dict[str, str], timeout: int, limit: int
) -> bytes:
    """Return bounded stdout from a successful command, withholding stderr."""
    if limit < 0:
        raise ValueError("Command output limit must be nonnegative")
    if timeout <= 0:
        raise subprocess.TimeoutExpired(command, timeout)
    deadline = monotonic() + timeout
    output = bytearray()
    with (
        selectors.DefaultSelector() as selector,
        subprocess.Popen(  # noqa: S603  The provider supplies argv, cwd and a scoped environment.
            command,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as process,
    ):
        try:
            if process.stdout is None:
                raise RuntimeError("Missing command output pipe")
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise subprocess.TimeoutExpired(command, timeout)
                chunk = os.read(process.stdout.fileno(), min(65536, limit + 1 - len(output)))
                if not chunk:
                    break
                output.extend(chunk)
                if len(output) > limit:
                    raise ValueError("Command output exceeded its limit")
            status = process.wait(timeout=max(0, deadline - monotonic()))
        except BaseException:
            terminate(process)
            raise
    if status:
        raise subprocess.CalledProcessError(status, command)
    return bytes(output)


def terminate(process: subprocess.Popen[bytes]) -> None:
    """Kill a subprocess's group and bound the wait to drain its pipes.

    The caller must have started the process in its own POSIX session.
    Raise ValueError if the output pipes do not close after termination.
    """
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    if process.poll() is None:
        process.kill()
    try:
        process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        # Reader threads may still hold the pipe locks if process tree
        # termination failed. Do not let Popen.__exit__ block closing those
        # handles; report incomplete cleanup and let process exit reclaim them.
        process.stdout = None
        process.stderr = None
        process.stdin = None
        raise ValueError(
            "Owned subprocess output drain timed out; inspect retained child state"
        ) from None
