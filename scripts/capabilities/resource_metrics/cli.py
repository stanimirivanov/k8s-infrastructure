"""Bind legacy imports to the selected provider checkout."""

from datetime import datetime as datetime

from src.k8s_infrastructure_provider.resource_metrics import Metrics, compat

from ... import local_kind as local_kind
from . import ROOT as ROOT
from . import certificates, serving

metrics_certificates = certificates
kubelet_serving = serving

NAME = compat.NAME
NODE_NAMES = compat.NODE_NAMES
csr_nodes = compat.csr_nodes
document = compat.document
identities = compat.identities
validate_health = compat.validate_health
window_seconds = compat.window_seconds
_metrics = Metrics(ROOT, local_kind)
inventory = _metrics.inventory
execute = _metrics.execute
main = _metrics.main
