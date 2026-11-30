"""Run Argo Workflows through its original module command."""

import sys

from .capabilities.argo_workflows import cli as _implementation
from .capabilities.argo_workflows.cli import (
    ADDON,
    CRDS,
    KINDS,
    MAX_MANIFEST_BYTES,
    NAMESPACE,
    ROOT,
    commands,
    download_manifest,
    execute,
    kubectl,
    load_selection,
    main,
    namespace_command,
    validate_live_namespace,
    validate_manifest,
    validate_namespace,
)

__all__ = [
    "ADDON",
    "CRDS",
    "KINDS",
    "MAX_MANIFEST_BYTES",
    "NAMESPACE",
    "ROOT",
    "commands",
    "download_manifest",
    "execute",
    "kubectl",
    "load_selection",
    "main",
    "namespace_command",
    "validate_live_namespace",
    "validate_manifest",
    "validate_namespace",
]

if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Preserve shared module state for existing callers and fixtures.
    sys.modules[__name__] = _implementation
