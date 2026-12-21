"""Bind the historical database qualification imports to the selected packages."""

from functools import partial

from src.k8s_infrastructure_provider import minimal_database as provider

from ..... import bootstrap_failure as failure
from .....capabilities.database import assets as database_assets
from .....capabilities.database import runtime as database_runtime
from .....capabilities.host_admission import observation as host_observation
from .....capabilities.host_admission import policy as host_admission
from .....capabilities.network import assets as network_assets
from .....capabilities.network import fixtures as network_fixtures
from .....capabilities.network import resources as pod_resources
from .....capabilities.network.runtime import comparable_spec, verify_pod_template
from .....kube.objects import contains, reference
from ... import runtime
from ...kubernetes import kube
from ...profile import MINIMAL_PROFILE, Target, identity, scheduler_envelopes
from ...state import read_bounded
from .. import bootstrap as minimal_bootstrap
from .. import network
from ..network import owner_uid
from . import probes, resources

controllers = provider.Controllers(lambda *a, **kw: kube(*a, **kw), runtime.remaining_timeout)
operations = provider.MinimalDatabase(
    database_runtime.operations,
    network.provider,
    controllers,
    resources.budget,
    probes.operations,
    network_fixtures.workloads,
)
Qualification = partial(provider.Rollout, provider=operations)
qualify = operations.qualify
pod_spec = provider.compat.pod_spec
check_pod = provider.compat.check_pod


def deployment_evidence(
    target: Target,
    manifest: dict,
    actual: dict | None,
    replicas: list[dict],
    pods: list[dict],
    staged: dict,
) -> tuple[str, dict]:
    return provider.compat.deployment_evidence(target, manifest, actual, (replicas, pods), staged)


admit_pod = controllers.admit_pod
install_support = controllers.install_support
create_objects = controllers.create_objects
wait_deployment = controllers.wait_deployment
restart_controller = controllers.restart_controller

__all__ = [
    "MINIMAL_PROFILE",
    "Qualification",
    "Target",
    "admit_pod",
    "check_pod",
    "comparable_spec",
    "contains",
    "create_objects",
    "database_assets",
    "database_runtime",
    "deployment_evidence",
    "failure",
    "host_admission",
    "host_observation",
    "identity",
    "scheduler_envelopes",
    "install_support",
    "kube",
    "minimal_bootstrap",
    "network",
    "network_assets",
    "network_fixtures",
    "owner_uid",
    "pod_resources",
    "pod_spec",
    "qualify",
    "read_bounded",
    "reference",
    "resources",
    "restart_controller",
    "runtime",
    "verify_pod_template",
    "wait_deployment",
]
