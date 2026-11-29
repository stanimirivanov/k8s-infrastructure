"""Preserve the original delegation imports."""

import sys

from .providers.local_kind.minimal_demo.delegation import cli as _implementation
from .providers.local_kind.minimal_demo.delegation.cli import (
    SECURITY,
    canonical_policy,
    canonical_template,
    check_document,
    check_prerequisites,
    configure,
    configure_recorded,
    exact_receipt,
    inspect,
    inspect_existing_job,
    install_group,
    main,
    preflight_attempt,
    preview,
    probe_images,
    qualification_operation,
    qualify,
    render_namespaces,
    verify_storage_helper,
    worker_headroom,
)
from .providers.local_kind.minimal_demo.delegation.cli import database_runtime as database_runtime
from .providers.local_kind.minimal_demo.delegation.cli import probe as probe

__all__ = [
    "SECURITY",
    "canonical_policy",
    "canonical_template",
    "check_document",
    "check_prerequisites",
    "configure",
    "configure_recorded",
    "exact_receipt",
    "inspect",
    "inspect_existing_job",
    "install_group",
    "main",
    "preflight_attempt",
    "preview",
    "probe_images",
    "qualification_operation",
    "qualify",
    "render_namespaces",
    "verify_storage_helper",
    "worker_headroom",
]

if __name__ == "__main__":
    raise SystemExit(_implementation.main())

# Share module state with the grouped implementation.
sys.modules[__name__] = _implementation
