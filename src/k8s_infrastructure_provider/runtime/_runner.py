"""Run private-input commands with cancellation, lock inheritance and progress."""

import os
import re
import select
import selectors
import subprocess  # noqa: S404  Explicit argv only, never shell commands.
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import TypedDict, Unpack

from ._diagnostics import CommandFailure
from ._processes import OutputLimitExceeded, _read_chunk

_STDOUT_LIMIT = 16 * 1024**2
_STDERR_LIMIT = 256 * 1024


class _Options(TypedDict, total=False):
    input_data: bytes | None
    timeout: int
    docker_context: str | None
    isolated_environment: dict[str, str] | None
    hold_lock: int | None
    cancelled: Event | None


def _report(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


def kubectl_denial(stderr: bytes) -> tuple[str, str] | None:
    """Read the denial category and DNS label from kubectl stderr."""
    admission = re.search(
        rb"ValidatingAdmissionPolicy '([a-z0-9.-]{1,253})' with binding '[a-z0-9.-]+' denied request:",
        stderr,
    )
    if admission:
        name = admission.group(1).decode("ascii")
        reason = stderr[admission.end() :].partition(b"\n")[0].strip()
        if reason == (
            b"failed to configure binding: "
            b"no params found for policy binding with `Deny` parameterNotFoundAction"
        ):
            return "admission-parameter-pending", name
        return "admission", name
    quota = re.search(rb"exceeded quota: ([a-z0-9.-]{1,253}),", stderr)
    if quota:
        return "quota", quota.group(1).decode("ascii")
    if b"Error from server (Forbidden)" in stderr and b" cannot " in stderr:
        return "authorization", "forbidden"
    return None


def _environment(options: _Options) -> dict[str, str]:
    isolated = options.get("isolated_environment")
    if isolated is not None:
        return isolated
    docker_context = options.get("docker_context")
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"KUBECONFIG", "KUBERNETES_MASTER"} and not key.startswith("HELM_KUBE")
    }
    if docker_context is not None:
        # Isolated profiles pin kind's Docker commands to a context.
        for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
            environment.pop(key, None)
        for key in list(environment):
            if key.startswith("KIND_EXPERIMENTAL_"):
                environment.pop(key)
        environment["DOCKER_CONTEXT"] = docker_context
    return environment


def _timeout(label: str, timeout: int) -> CommandFailure:
    return CommandFailure(
        f"{label} timed out after {timeout}s; inspect the local target", timed_out=True
    )


@dataclass(frozen=True)
class CommandRunner:
    """Keep credentials private and retain the inherited lock through cancellation."""

    default_timeout: int
    progress_interval = 10

    def __call__(self, command: list[str], **options: Unpack[_Options]) -> str:
        """Run an explicit command in its own session and return private UTF-8 output."""
        from . import terminate

        timeout = options.get("timeout", self.default_timeout)
        if timeout <= 0:
            raise ValueError("Command timeout must be positive")
        cancelled, hold_lock = options.get("cancelled"), options.get("hold_lock")
        # Arguments and output may contain credentials.
        label = Path(command[0]).stem
        if cancelled is not None:
            if cancelled.is_set():
                raise KeyboardInterrupt
            # The command's own watchdog retains the inherited lock and can stop
            # this process group even if the Python controller is killed.
            command = ["timeout", "--kill-after=2s", f"{timeout}s", *command]
        _report(f"Starting {label} command...")
        started = time.monotonic()
        with subprocess.Popen(  # noqa: S603  Explicit provider argv and scoped environment.
            command,
            stdin=subprocess.PIPE if options.get("input_data") is not None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**_environment(options), "KIND_EXPERIMENTAL_PROVIDER": "docker"},
            start_new_session=True,
            pass_fds=() if hold_lock is None else (hold_lock,),
        ) as process:
            try:
                stdout, stderr = self._communicate(process, label, started, options)
            except BaseException:
                terminate(process)
                raise
        if cancelled is not None and process.returncode in (124, 137, -9):
            raise _timeout(label, timeout)
        if process.returncode:
            # Never echo a kubeconfig or captured authentication data.
            raise CommandFailure(
                f"{label} failed (exit {process.returncode}); inspect the local cluster",
                exit_code=process.returncode,
                denial=kubectl_denial(stderr) if label == "kubectl" else None,
            )
        try:
            output = stdout.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError(f"{label} returned invalid UTF-8; output withheld") from None
        _report(f"Completed {label} command.")
        return output

    def _communicate(
        self, process: subprocess.Popen[bytes], label: str, started: float, options: _Options
    ) -> tuple[bytes, bytes]:
        timeout = options.get("timeout", self.default_timeout)
        cancelled = options.get("cancelled")
        stdout, stderr = bytearray(), bytearray()
        with selectors.DefaultSelector() as selector:
            pending = _register(selector, process, options.get("input_data"), stdout, stderr)
            next_progress = started + self.progress_interval
            while True:
                if cancelled is not None and cancelled.is_set():
                    raise KeyboardInterrupt
                now = time.monotonic()
                if now >= started + timeout:
                    raise _timeout(label, timeout)
                if now >= next_progress:
                    _report(f"Still running {label} command ({int(now - started)}s elapsed)...")
                    next_progress = now + self.progress_interval
                wait = min(started + timeout, next_progress) - now
                if cancelled is not None:
                    wait = min(wait, 1)
                if selector.get_map():
                    pending = _exchange(selector, wait, pending, label)
                elif _exited(process, wait, cancelled):
                    return bytes(stdout), bytes(stderr)


def _exited(process: subprocess.Popen[bytes], wait: float, cancelled: Event | None) -> bool:
    """A child can close both pipes before exiting."""
    try:
        process.wait(timeout=wait)
    except subprocess.TimeoutExpired:
        return False
    if cancelled is not None and cancelled.is_set():
        raise KeyboardInterrupt
    return True


def _register(
    selector: selectors.BaseSelector,
    process: subprocess.Popen[bytes],
    data: bytes | None,
    stdout: bytearray,
    stderr: bytearray,
) -> memoryview:
    if process.stdout is None or process.stderr is None:
        raise RuntimeError("Missing command output pipes")
    selector.register(process.stdout, selectors.EVENT_READ, ("stdout", stdout, _STDOUT_LIMIT))
    selector.register(process.stderr, selectors.EVENT_READ, ("stderr", stderr, _STDERR_LIMIT))
    if process.stdin is not None:
        if data:
            selector.register(process.stdin, selectors.EVENT_WRITE, process.stdin)
        else:
            process.stdin.close()
    return memoryview(data or b"")


def _write(fd: int, pending: memoryview) -> memoryview:
    # POSIX guarantees this much room after writable readiness.
    try:
        return pending[os.write(fd, pending[: select.PIPE_BUF]) :]
    except BrokenPipeError:
        return pending[:0]


def _exchange(
    selector: selectors.BaseSelector, wait: float, pending: memoryview, label: str
) -> memoryview:
    """Give each ready pipe one turn before rechecking cancellation and time."""
    for key, events in selector.select(wait):
        if events & selectors.EVENT_WRITE:
            pending = _write(key.fd, pending)
            if not pending:
                selector.unregister(key.fd)
                key.data.close()
        else:
            stream, output, limit = key.data
            try:
                if not _read_chunk(key.fd, output, limit):
                    selector.unregister(key.fd)
            except OutputLimitExceeded:
                raise CommandFailure(
                    f"{label} {stream} exceeded {limit} bytes; output withheld; "
                    "inspect the local target before retrying"
                ) from None
    return pending
