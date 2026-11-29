"""Preserve the original physical host observation imports."""

import sys

from .capabilities.host_admission import observation as _implementation
from .capabilities.host_admission.observation import (
    CGROUP_ROOT,
    allocated_disk_bytes,
    collect,
    collector_cgroup,
    host_id,
    mem_available,
    memory_observation,
    mount_points,
    mount_records,
    observe,
    ordinary_path,
    physical_filesystem,
)

__all__ = [
    "CGROUP_ROOT",
    "allocated_disk_bytes",
    "collect",
    "collector_cgroup",
    "host_id",
    "mem_available",
    "memory_observation",
    "mount_points",
    "mount_records",
    "observe",
    "ordinary_path",
    "physical_filesystem",
]

# Keep legacy and relocated imports on the same module state.
sys.modules[__name__] = _implementation
