"""Bound command output and report classified failures without private data."""

from .. import records  # noqa: TID252  Preserve the selected journal codec.
from ._diagnostics import CommandFailure, Failure, IdentityMismatch, evidence, phase
from ._processes import OutputLimitExceeded, checked_output, terminate
from ._runner import CommandRunner, kubectl_denial

__all__ = [
    "records",
    "CommandRunner",
    "kubectl_denial",
    "CommandFailure",
    "Failure",
    "IdentityMismatch",
    "OutputLimitExceeded",
    "checked_output",
    "evidence",
    "phase",
    "terminate",
]
