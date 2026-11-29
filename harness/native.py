"""Run offline tools with bounded execution and captured output."""

import os
import selectors
import signal
import subprocess
from pathlib import Path
from time import monotonic
from typing import TextIO

DIAGNOSTIC_LIMIT = 64 * 1024


def write_diagnostics(output: bytes, stream: TextIO, *, limit: int = DIAGNOSTIC_LIMIT) -> None:
    """Forward bounded native output to the original stream."""
    stream.write(output[:limit].decode("utf-8", errors="replace"))
    if len(output) > limit:
        stream.write("\n[Native diagnostic output truncated.]\n")
    stream.flush()


def run_tool(
    command: list[str],
    root: Path,
    *,
    timeout: int,
    stdout_limit: int = DIAGNOSTIC_LIMIT,
    stderr_limit: int = DIAGNOSTIC_LIMIT,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Capture a native exit status and a bounded prefix of each stream.

    Each prefix retains one extra byte to signal truncation. Run the
    tool without input and terminate its session if it exceeds the
    deadline or the caller is interrupted.

    Raises:
        OSError: The subprocess or its streams could not be accessed.
        subprocess.TimeoutExpired: The tool exceeded its time limit.
    """
    deadline = monotonic() + timeout
    with (
        selectors.DefaultSelector() as selector,
        subprocess.Popen(
            command,
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as process,
    ):
        assert process.stdout is not None and process.stderr is not None
        stdout, stderr = bytearray(), bytearray()
        try:
            selector.register(process.stdout, selectors.EVENT_READ, (stdout, stdout_limit))
            selector.register(process.stderr, selectors.EVENT_READ, (stderr, stderr_limit))
            while selector.get_map():
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                for key, _ in selector.select(remaining):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fd)
                        continue
                    buffer, limit = key.data
                    buffer.extend(chunk[: limit + 1 - len(buffer)])
            status = process.wait(timeout=max(0, deadline - monotonic()))
        except BaseException as error:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if isinstance(error, subprocess.TimeoutExpired):
                error.output = bytes(stdout)
                error.stderr = bytes(stderr)
            raise
    return subprocess.CompletedProcess(command, status, bytes(stdout), bytes(stderr))
