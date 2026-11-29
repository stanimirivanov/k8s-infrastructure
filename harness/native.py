"""Run native tools with bounded execution and captured output."""

import os
import selectors
import signal
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from pathlib import Path
from time import monotonic
from typing import BinaryIO, TextIO

DIAGNOSTIC_LIMIT = 64 * 1024


def write_diagnostics(output: bytes, stream: TextIO, *, limit: int = DIAGNOSTIC_LIMIT) -> None:
    """Forward bounded native output to the original stream."""
    stream.write(output[:limit].decode("utf-8", errors="replace"))
    if len(output) > limit:
        stream.write("\n[Native diagnostic output truncated.]\n")
    stream.flush()


@contextmanager
def _sigterm_cancellation() -> Iterator[Callable[[], None]]:
    armed = False
    cancelled = False

    def cancel(signum: int, _frame: object) -> None:
        nonlocal cancelled
        if cancelled:
            return
        cancelled = True
        if armed:
            raise SystemExit(128 + signum)

    def arm() -> None:
        nonlocal armed
        armed = True
        if cancelled:
            raise SystemExit(128 + signal.SIGTERM)

    previous = signal.signal(signal.SIGTERM, cancel)
    try:
        yield arm
    finally:
        signal.signal(signal.SIGTERM, previous)


def run_tool(
    command: list[str],
    root: Path,
    *,
    timeout: int,
    stdout_limit: int = DIAGNOSTIC_LIMIT,
    stderr_limit: int = DIAGNOSTIC_LIMIT,
    env: dict[str, str] | None = None,
    stdin: BinaryIO | None = None,
    cancel_on_sigterm: bool = False,
    on_cancel: Callable[[bytes, bytes], None] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Capture a native exit status and a bounded prefix of each stream.

    Each prefix retains one extra byte to signal truncation. Run the
    tool without input unless given a readable file. Terminate its
    session on a deadline or interruption. A main-thread caller can opt
    in to treating SIGTERM as an interruption with exit status 143.
    An optional callback receives bounded output on interruption.

    Raises:
        OSError: The subprocess or its streams could not be accessed.
        subprocess.TimeoutExpired: The tool exceeded its time limit.
    """
    deadline = monotonic() + timeout
    cancellation = _sigterm_cancellation() if cancel_on_sigterm else nullcontext()
    with (
        cancellation as arm_cancellation,
        selectors.DefaultSelector() as selector,
        subprocess.Popen(
            command,
            cwd=root,
            env=env,
            stdin=stdin if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as process,
    ):
        assert process.stdout is not None and process.stderr is not None
        stdout, stderr = bytearray(), bytearray()
        streams = ((process.stdout, stdout, stdout_limit), (process.stderr, stderr, stderr_limit))
        try:
            # Defer cancellation until the process can be reaped.
            if arm_cancellation is not None:
                arm_cancellation()
            for stream, buffer, limit in streams:
                selector.register(stream, selectors.EVENT_READ, (buffer, limit))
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
            elif on_cancel is not None and isinstance(error, (SystemExit, KeyboardInterrupt)):
                # Read pending output without waiting for writers.
                for stream, buffer, limit in streams:
                    available = limit + 1 - len(buffer)
                    if available > 0:
                        fd = stream.fileno()
                        os.set_blocking(fd, False)
                        with suppress(BlockingIOError):
                            buffer.extend(os.read(fd, available))
                on_cancel(bytes(stdout), bytes(stderr))
            raise
    return subprocess.CompletedProcess(command, status, bytes(stdout), bytes(stderr))
