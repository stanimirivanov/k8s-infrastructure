"""Bind the reviewed image selection to disposable capacity checks."""

from src.k8s_infrastructure_qualification.capacity import Qualification

from ....capabilities.network.assets import selection
from ..profile import LABEL
from .cli import operations as capacity

operations = Qualification(capacity, selection, LABEL)
preview = operations.preview
priority_class = operations.priority_class
check_priority_class = operations.check_priority_class
pod = operations.pod
observe_pod = operations.observe_pod
wait_probe = operations.wait_probe
guard = operations.guard
check_namespace = operations.check_namespace
delete_probe = operations.delete_probe
qualify = operations.qualify
