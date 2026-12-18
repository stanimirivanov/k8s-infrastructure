"""Evaluate physical headroom offline or explicitly sample the selected Linux host."""

from . import _compat as compat
from ._cli import main, source_digest
from ._observation import Observation, host_id, observe
from ._policy import Decision, Refusal, evaluate, validate

__all__ = [
    "Decision",
    "Observation",
    "evaluate",
    "validate",
    "host_id",
    "observe",
    "main",
    "Refusal",
    "source_digest",
    "compat",
]
