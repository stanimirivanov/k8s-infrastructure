"""Bound subprocess output and terminate groups owned by command adapters."""

from __future__ import annotations

import os
import selectors
import signal
import subprocess  # noqa: S404  Only explicit argument vectors, never shell commands.
from contextlib import nullcontext, suppress
from pathlib import Path
from time import monotonic
from typing import BinaryIO, NotRequired, TypedDict, Unpack


class OutputLimitExceeded(ValueError):
    """The selected stream exceeded its byte budget."""


class _Options(TypedDict):
    env: dict[str, str]
    timeout: int
    limit: int
    stdin: NotRequired[BinaryIO | None]
    trace: NotRequired[bool]
    log: NotRequired[Path | None]
    umask: NotRequired[int]
    pass_fds: NotRequired[tuple[int, ...]]


def checked_output(command: list[str], cwd: Path, **options: Unpack[_Options]) -> bytes:
    """Bound stdout or a private stderr trace. Redirect diagnostics only to a caller-checked log."""
    timeout, limit = options["timeout"], options["limit"]
    trace, log = options.get("trace", False), options.get("log")
    if limit < 0:
        raise ValueError("Command output limit must be nonnegative")
    if timeout <= 0:
        raise subprocess.TimeoutExpired(command, timeout)
    deadline = monotonic() + timeout
    with (
        log.open("ab") if log else nullcontext() as diagnostics,
        selectors.DefaultSelector() as selector,
        subprocess.Popen(  # noqa: S603  The provider supplies argv, cwd and a scoped environment.
            command,
            cwd=cwd,
            env=options["env"],
            stdin=options.get("stdin") or subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if trace else subprocess.PIPE,
            stderr=_stderr(trace=trace, log=log),
            start_new_session=True,
            pass_fds=options.get("pass_fds", ()),
            umask=options.get("umask", -1),
        ) as process,
    ):
        try:
            pipe = process.stderr if trace else process.stdout
            if pipe is None:
                raise RuntimeError("Missing command output pipe")
            output = _read(selector, pipe.fileno(), deadline, options, command)
            status = process.wait(timeout=max(0, deadline - monotonic()))
            if diagnostics:
                diagnostics.write(output)
        except BaseException:
            terminate(process)
            raise
    if status:
        raise subprocess.CalledProcessError(status, command)
    return output


def _stderr(*, trace: bool, log: Path | None) -> int:
    if trace:
        return subprocess.PIPE
    return subprocess.STDOUT if log else subprocess.DEVNULL


def _read(
    selector: selectors.BaseSelector,
    fd: int,
    deadline: float,
    options: _Options,
    command: list[str],
) -> bytes:
    output = bytearray()
    timeout, limit = options["timeout"], options["limit"]
    selector.register(fd, selectors.EVENT_READ)
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0 or not selector.select(remaining):
            raise subprocess.TimeoutExpired(command, timeout)
        chunk = os.read(fd, min(65536, limit + 1 - len(output)))
        if not chunk:
            break
        output.extend(chunk)
        if len(output) > limit:
            raise OutputLimitExceeded("Command output exceeded its limit")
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
