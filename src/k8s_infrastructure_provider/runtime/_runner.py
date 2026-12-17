"""Run private-input commands with cancellation, lock inheritance and progress."""

import os
import re
import subprocess  # noqa: S404  Explicit argv only, never shell commands.
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import TypedDict, Unpack

from ._diagnostics import CommandFailure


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
        cancelled, data = options.get("cancelled"), options.get("input_data")
        interval = 1 if cancelled is not None else self.progress_interval
        next_progress = started + self.progress_interval
        while True:
            if cancelled is not None and cancelled.is_set():
                raise KeyboardInterrupt
            remaining = started + timeout - time.monotonic()
            if remaining <= 0:
                raise _timeout(label, timeout)
            try:
                return process.communicate(input=data, timeout=min(interval, remaining))
            except subprocess.TimeoutExpired:
                # communicate retains the unsent part of private input.
                data = None
                now = time.monotonic()
                if cancelled is None or now >= next_progress:
                    _report(f"Still running {label} command ({int(now - started)}s elapsed)...")
                    next_progress = now + self.progress_interval
