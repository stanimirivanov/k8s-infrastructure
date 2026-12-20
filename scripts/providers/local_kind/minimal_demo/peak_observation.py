"""Keep original Kubernetes and kernel observation imports for Argo."""

from src.k8s_infrastructure_provider.resource_peaks import compat

from .resource_peaks import sampler

API_LIMIT = compat.inventory.API_LIMIT
ATTEMPT_LIMIT = compat.inventory.ATTEMPT_LIMIT
CONTAINERS = compat.inventory.CONTAINERS
ID = compat.inventory.ID
NAME = compat.inventory.NAME
POD_LIMIT = compat.inventory.POD_LIMIT
POD_SLICE = compat.inventory.POD_SLICE
SCOPE = compat.inventory.SCOPE
SCOPE_LIMIT = compat.inventory.SCOPE_LIMIT
SECOND = compat.model.SECOND
UID = compat.inventory.UID
api_get = compat.native.api_get
api_timestamp = compat.inventory.api_timestamp
attempt = compat.inventory.attempt
container_scopes = compat.native.container_scopes
inventory = compat.native.inventory
observe_filesystems = compat.native.observe_filesystems
physical_ids = compat.native.physical_ids
physical_paths = sampler.physical_paths
pod_attempts = compat.inventory.pod_attempts
read_api = compat.native.read_api
token = compat.inventory.token
verify_incarnation = compat.native.verify_incarnation
