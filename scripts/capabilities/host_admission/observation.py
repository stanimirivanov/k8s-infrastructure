"""Share the selected observation module with consumers and their fixtures."""

import sys
from typing import TYPE_CHECKING

from src.k8s_infrastructure_provider.host_admission import compat

if TYPE_CHECKING:
    from src.k8s_infrastructure_provider.host_admission import Observation as Observation

    CGROUP_ROOT = compat.observation.CGROUP_ROOT
    allocated_disk_bytes = compat.observation.allocated_disk_bytes
    collect = compat.observation.collect
    collector_cgroup = compat.observation.collector_cgroup
    host_id = compat.observation.host_id
    mem_available = compat.observation.mem_available
    memory_observation = compat.observation.memory_observation
    mount_points = compat.observation.mount_points
    mount_records = compat.observation.mount_records
    observe = compat.observation.observe
    ordinary_path = compat.observation.ordinary_path
    physical_filesystem = compat.observation.physical_filesystem

sys.modules[__name__] = compat.observation
