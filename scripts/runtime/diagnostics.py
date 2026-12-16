"""Report bootstrap failures using allowlisted diagnostic fields."""

import subprocess
from collections.abc import Iterator
from contextlib import contextmanager

from src.k8s_infrastructure_provider.asset_transport import (
    AssetWorkerError,
    DownloadError,
    failure_evidence,
)

from ..local_kind import CommandFailure


class IdentityMismatch(ValueError):
    """An exact target identity differs from its verified reference."""


class Failure(ValueError):
    """Carry already classified failure evidence across bootstrap phases."""

    def __init__(self, evidence: dict) -> None:
        self.evidence = evidence
        super().__init__(f"{evidence['category']}: {evidence['phase']}")


def evidence(error: BaseException, phase: str, category: str = "internal-defect") -> dict:
    """Classify a failure without copying its message or command output."""
    if isinstance(error, Failure):
        return error.evidence
    result = {"category": category, "phase": phase}
    if isinstance(error, IdentityMismatch):
        result["category"] = "identity-mismatch"
    elif isinstance(error, (DownloadError, AssetWorkerError)):
        return failure_evidence(error, phase)
    elif isinstance(error, (TimeoutError, subprocess.TimeoutExpired)) or (
        isinstance(error, CommandFailure) and error.timed_out
    ):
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
    except (Exception, KeyboardInterrupt) as error:
        raise Failure(evidence(error, name, category)) from None
