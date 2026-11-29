"""Preserve the existing bounded docker command and import path."""

import sys

from .providers.local_kind.minimal_demo import docker as _implementation
from .providers.local_kind.minimal_demo.docker import (
    INSPECT,
    forward,
    intercept,
    main,
    node_arguments,
    policy,
    prepare,
    read_journals,
    recorded_id,
    shutil,
    write_receipt,
)

__all__ = [
    "INSPECT",
    "forward",
    "intercept",
    "main",
    "node_arguments",
    "policy",
    "prepare",
    "read_journals",
    "recorded_id",
    "shutil",
    "write_receipt",
]

if __name__ == "__main__":
    raise SystemExit(main())

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
