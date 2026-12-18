"""Bind legacy imports to the selected provider checkout."""

from src.k8s_infrastructure_provider.resource_metrics import compat

from ... import local_kind as local_kind
from . import certificates

metrics_certificates = certificates
CONFIG = compat.CONFIG
BACKUP = compat.BACKUP
KubeletLoader = compat.KubeletLoader
unique_mapping = compat.unique_mapping
bootstrap_configuration = compat.bootstrap_configuration
_serving = compat.Serving(local_kind)
container_id = _serving.container_id
enable = _serving.enable
approve = _serving.approve
