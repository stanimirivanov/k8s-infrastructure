"""Report bootstrap failures using allowlisted diagnostic fields."""

import subprocess  # noqa: S404  Classify exceptions only, without invoking commands.
from collections.abc import Iterator
from contextlib import contextmanager


class CommandFailure(ValueError):
    """Carry allowlisted command failure details as a ValueError."""

    def __init__(
        self,
        message: str,
        *,
        exit_code: int | None = None,
        timed_out: bool = False,
        denial: tuple[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.timed_out = timed_out
        self.denial = denial


class IdentityMismatch(ValueError):
    """An exact target identity differs from its verified reference."""


class Failure(ValueError):
    """Carry already classified failure evidence across bootstrap phases."""

    def __init__(self, evidence: dict[str, object]) -> None:
        self.evidence = evidence
        super().__init__(f"{evidence['category']}: {evidence['phase']}")


def evidence(
    error: BaseException, phase: str, category: str = "internal-defect"
) -> dict[str, object]:
    """Classify a failure without copying its message or command output."""
    # Absolute imports could mix installed and reviewed checkout exception classes.
    from .. import assets  # noqa: TID252  Keep each source tree self-contained.

    if isinstance(error, Failure):
        return error.evidence
    result: dict[str, object] = {"category": category, "phase": phase}
    if isinstance(error, IdentityMismatch):
        result["category"] = "identity-mismatch"
    elif isinstance(
        error,
        (
            assets.DownloadError,
            assets.compat.AssetWorkerError,
            TimeoutError,
            subprocess.TimeoutExpired,
        ),
    ):
        return assets.failure_evidence(error, phase)
    elif isinstance(error, CommandFailure) and error.timed_out:
        result.update(category="timeout", timedOut=True)
    elif isinstance(error, (CommandFailure, subprocess.CalledProcessError)):
        result.update(
            category="dependency-failure",
            exitCode=error.exit_code if isinstance(error, CommandFailure) else error.returncode,
        )
    elif isinstance(error, FileNotFoundError):
        result["category"] = "missing-prerequisite"
    elif isinstance(error, KeyboardInterrupt):
        result["category"] = "cancelled"
    elif not isinstance(error, (ValueError, OSError)):
        result["category"] = "internal-defect"
    return result


@contextmanager
def phase(name: str, category: str) -> Iterator[None]:
    """Report a phase's failure or cancellation with safe evidence."""
    try:
        yield
    except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001  Redact even unexpected provider errors.
        raise Failure(evidence(error, name, category)) from None
