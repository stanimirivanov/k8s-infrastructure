"""Bind installation to the selected kind lifecycle and Kubernetes adapter."""

from src.k8s_infrastructure_provider import reference as reference
from src.k8s_infrastructure_provider.database import Database, compat

from ...providers.local_kind import lifecycle
from ...providers.local_kind.kubernetes import create_identified, kube
from ...providers.local_kind.minimal_demo.foundation import bounded_storage_config
from ..network.runtime import health as network_health
from .assets import operations as assets

BUILTINS = compat.BUILTINS
operations = Database(
    assets,
    lifecycle.operations,
    lambda *a, **kw: kube(*a, **kw),
    create_identified,
    lambda target: network_health(target),
    bounded_storage_config,
)
inventory = operations.inventory
apply_objects = operations.apply_objects
verify_driver = operations.verify_driver
observe = operations.observe
materialize = operations.materialize
install = operations.install
install_rendered = operations.install_rendered
health = operations.health
