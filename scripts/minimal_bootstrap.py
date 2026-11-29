"""Preserve the existing minimal bootstrap command and import path."""

import sys

from .providers.local_kind.minimal_demo import bootstrap as _implementation
from .providers.local_kind.minimal_demo.bootstrap import (
    NETWORK_RELEASE_PATH,
    ROOT,
    admission,
    artifact_path,
    cached_image,
    check_allocatable,
    configure_capacity,
    create,
    down,
    environment,
    host,
    kernel_metrics,
    main,
    native_process,
    network_bootstrap,
    network_operation,
    node_metrics,
    option,
    peer,
    physical_engine,
    preview,
    qualify,
    run_kind,
    runtime,
    source_digest,
    state,
    tooling_metrics,
    validate_engine,
    validate_request,
    verify_journals,
    verify_stores,
    write_receipt,
)

__all__ = [
    "NETWORK_RELEASE_PATH",
    "ROOT",
    "admission",
    "artifact_path",
    "cached_image",
    "check_allocatable",
    "configure_capacity",
    "create",
    "down",
    "environment",
    "host",
    "kernel_metrics",
    "main",
    "native_process",
    "network_bootstrap",
    "network_operation",
    "node_metrics",
    "option",
    "peer",
    "physical_engine",
    "preview",
    "qualify",
    "run_kind",
    "runtime",
    "source_digest",
    "state",
    "tooling_metrics",
    "validate_engine",
    "validate_request",
    "verify_journals",
    "verify_stores",
    "write_receipt",
]

if __name__ == "__main__":
    raise SystemExit(main())

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
