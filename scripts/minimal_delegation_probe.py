"""Preserve the original delegation probe imports."""

import sys

from .providers.local_kind.minimal_demo.delegation import probe as _implementation
from .providers.local_kind.minimal_demo.delegation.probe import (
    as_account,
    assert_job_marker_required,
    assert_unrelated_jobs,
    claim,
    create,
    decision,
    denied,
    prove,
    prove_operator_authority,
    prove_routine_admission,
    prove_storage,
    pvc_delete,
    routine_controller,
    run_job,
)

__all__ = [
    "as_account",
    "assert_job_marker_required",
    "assert_unrelated_jobs",
    "claim",
    "create",
    "decision",
    "denied",
    "prove",
    "prove_operator_authority",
    "prove_routine_admission",
    "prove_storage",
    "pvc_delete",
    "routine_controller",
    "run_job",
]

# Share module state with the grouped implementation.
sys.modules[__name__] = _implementation
