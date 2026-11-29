"""Preserve the original bounded local consumer runtime imports."""

import sys

from .providers.local_kind import runtime as _implementation
from .providers.local_kind.runtime import (
    COMMAND_TIMEOUT,
    LABEL,
    NODE_FORMAT,
    CommandFailure,
    Target,
    check_readiness,
    clusters,
    command,
    deadline,
    engine,
    incarnation,
    inspect_node,
    kubectl,
    load_profile,
    node_identity,
    prerequisites,
    read_bounded,
    read_readiness,
    remaining_timeout,
    run,
    time,
    tools,
    verify_allocatable,
    verify_context,
    verify_listener,
    verify_nodes,
)

__all__ = [
    "COMMAND_TIMEOUT",
    "LABEL",
    "NODE_FORMAT",
    "CommandFailure",
    "Target",
    "check_readiness",
    "clusters",
    "command",
    "deadline",
    "engine",
    "incarnation",
    "inspect_node",
    "kubectl",
    "load_profile",
    "node_identity",
    "prerequisites",
    "read_bounded",
    "read_readiness",
    "remaining_timeout",
    "run",
    "time",
    "tools",
    "verify_allocatable",
    "verify_context",
    "verify_listener",
    "verify_nodes",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
