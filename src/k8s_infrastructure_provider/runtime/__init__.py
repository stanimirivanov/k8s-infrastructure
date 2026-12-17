"""Bound command output and report classified failures without private data."""

from ._diagnostics import CommandFailure, Failure, IdentityMismatch, evidence, phase
from ._processes import checked_output, terminate
from ._runner import CommandRunner, kubectl_denial

__all__ = [
    "CommandRunner",
    "kubectl_denial",
    "CommandFailure",
    "Failure",
    "IdentityMismatch",
    "checked_output",
    "evidence",
    "phase",
    "terminate",
]
