"""Preserve the original minimal-demo peak observation imports."""

import sys

from .providers.local_kind.minimal_demo import peak_observation as _implementation
from .providers.local_kind.minimal_demo.peak_observation import (
    API_LIMIT,
    ATTEMPT_LIMIT,
    CONTAINERS,
    ID,
    NAME,
    POD_LIMIT,
    POD_SLICE,
    SCOPE,
    SCOPE_LIMIT,
    SECOND,
    UID,
    api_get,
    api_timestamp,
    attempt,
    container_scopes,
    inventory,
    observe_filesystems,
    physical_ids,
    physical_paths,
    pod_attempts,
    read_api,
    token,
    verify_incarnation,
)

__all__ = [
    "API_LIMIT",
    "ATTEMPT_LIMIT",
    "CONTAINERS",
    "ID",
    "NAME",
    "POD_LIMIT",
    "POD_SLICE",
    "SCOPE",
    "SCOPE_LIMIT",
    "SECOND",
    "UID",
    "api_get",
    "api_timestamp",
    "attempt",
    "container_scopes",
    "inventory",
    "observe_filesystems",
    "physical_ids",
    "physical_paths",
    "pod_attempts",
    "read_api",
    "token",
    "verify_incarnation",
]

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
