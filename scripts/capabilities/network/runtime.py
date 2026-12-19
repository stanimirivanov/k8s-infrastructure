"""Bind CNI operations to this checkout's lifecycle and target-scoped kubectl."""

from src.k8s_infrastructure_provider import Readiness as Readiness
from src.k8s_infrastructure_provider.network import Network, compat
from src.k8s_infrastructure_provider.network import listener_available as listener_available
from src.k8s_infrastructure_provider.network import require_profile as require_profile

from ...providers.local_kind import lifecycle as consumer_lifecycle
from ...providers.local_kind.kubernetes import kube
from .assets import download as download
from .assets import operations as assets

operations = Network(
    assets, consumer_lifecycle.operations, lambda *args, **kwargs: kube(*args, **kwargs)
)
inventory = operations.inventory
apply_objects = operations.apply_objects
install = operations.install
require_fresh_cni = operations.require_fresh_cni
install_apis = operations.install_apis
observe = operations.observe
health = operations.health
resume = operations.resume
wait_controller = operations.wait_controller
comparable_spec = compat.comparable_spec
verify_pod_template = compat.verify_pod_template
