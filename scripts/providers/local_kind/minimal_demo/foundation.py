"""Supply the selected image declaration for legacy foundation callers."""

from src.k8s_infrastructure_provider.cold_start import Foundation, compat
from src.k8s_infrastructure_provider.cold_start import (
    kubeadm_configuration as kubeadm_configuration,
)

from ....capabilities.database.assets import selection

operations = Foundation(selection)
bounded_storage_config = operations.bounded_storage_config
prepare_control_plane = operations.prepare_control_plane
CONTROL_PLANE = compat.foundation.CONTROL_PLANE
COREDNS = compat.foundation.COREDNS
PATCH_DIRECTORY = compat.foundation.PATCH_DIRECTORY
PROVISIONER = compat.foundation.PROVISIONER
STORAGE_HELPER = compat.foundation.STORAGE_HELPER
STORAGE_MANIFEST = compat.foundation.STORAGE_MANIFEST
WORKER_SELECTOR = compat.foundation.WORKER_SELECTOR
resources = compat.foundation.resources
