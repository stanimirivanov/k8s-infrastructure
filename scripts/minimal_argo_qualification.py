"""Preserve the original minimal-demo Argo qualification imports."""

import sys

from .providers.local_kind.minimal_demo.argo import qualification as _implementation
from .providers.local_kind.minimal_demo.argo.qualification import (
    assess,
    check_sample_counters,
    check_sampling,
    complete_tooling_charge,
    controller_coverage,
    initializer_peaks,
    live_rows,
    peak_records,
    valid_counter,
)

__all__ = [
    "assess",
    "check_sample_counters",
    "check_sampling",
    "complete_tooling_charge",
    "controller_coverage",
    "initializer_peaks",
    "live_rows",
    "peak_records",
    "valid_counter",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
