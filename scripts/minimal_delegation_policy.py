"""Preserve the original delegation policy imports."""

import sys

from .providers.local_kind.minimal_demo.delegation import policy as _implementation
from .providers.local_kind.minimal_demo.delegation.policy import (
    ATTEMPT_LABEL,
    CONTAINER_FIELDS,
    JOB_LABELS,
    NAMESPACE_LABEL,
    OPERATIONS,
    OWNER_LABEL,
    POD_FIELDS,
    RECONCILER,
    ROUTINE_CLAIM_PREFIX,
    ROUTINE_LABEL,
    ROUTINE_RUNTIME,
    Operation,
    job_policy,
    load_operation,
    namespaces,
    operations_namespace,
    policy,
    render,
    routine_policy,
    routine_quota,
    username,
    validate_container,
)

__all__ = [
    "ATTEMPT_LABEL",
    "CONTAINER_FIELDS",
    "JOB_LABELS",
    "NAMESPACE_LABEL",
    "OPERATIONS",
    "OWNER_LABEL",
    "Operation",
    "POD_FIELDS",
    "RECONCILER",
    "ROUTINE_CLAIM_PREFIX",
    "ROUTINE_LABEL",
    "ROUTINE_RUNTIME",
    "job_policy",
    "load_operation",
    "namespaces",
    "operations_namespace",
    "policy",
    "render",
    "routine_policy",
    "routine_quota",
    "username",
    "validate_container",
]

# Share module state with the grouped implementation.
sys.modules[__name__] = _implementation
