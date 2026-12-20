"""Bind legacy minimal-demo callers to this checkout's bounded network operations."""

from collections.abc import Callable
from pathlib import Path

from src.k8s_infrastructure_provider.image_staging import NodeImages
from src.k8s_infrastructure_provider.minimal_network import MinimalNetwork, NetworkRun, compat
from src.k8s_infrastructure_qualification.network import MinimalQualification

from .... import bootstrap_failure
from ....capabilities.host_admission import observation, policy
from ....capabilities.network import assets
from ....capabilities.network import qualification as network_qualification
from ....capabilities.network import resources as resources
from ....capabilities.network import runtime as network
from ....capabilities.network.fixtures import workloads
from ....kube.objects import contains as contains
from ....kube.objects import reference as reference
from .. import profile
from .. import runtime as runtime
from ..kubernetes import kube as kube
from ..profile import Target
from . import bootstrap as minimal_bootstrap
from . import foundation as _foundation

MINIMAL_PROFILE = profile.MINIMAL_PROFILE
DelegationTarget = profile.DelegationTarget
identity = profile.identity
load_profile = profile.load_profile
scheduler_envelopes = profile.scheduler_envelopes
RELEASE_FILE = assets.RELEASE_FILE
SELECTION_LABEL = assets.SELECTION_LABEL
download_bounded = assets.download_bounded
ownership_labels = assets.ownership_labels
render = assets.render
selection = assets.selection
minimal_foundation = _foundation
failure = bootstrap_failure
host_observation = observation
host_admission = policy

provider = MinimalNetwork(network.operations, minimal_bootstrap.operations)
operations = MinimalQualification(provider, network_qualification.operations)
qualify = operations.qualify
list_resources = provider.list_resources
foundation = provider.foundation
guarded_foundation = provider.guarded_foundation
controller_pods = provider.controller_pods
fixture_pods = provider.fixture_pods
cached_images = provider.cached_images
staged_images = provider.staged_images
record_peaks = provider.record_peaks
check_failure_events = provider.check_failure_events
_images = NodeImages(minimal_bootstrap.operations)
image_command = _images.image_command
docker_at_endpoint = _images.docker_at_endpoint
repository_digest = _images.repository_digest
inspect_staged_image = _images.inspect_staged_image
disk_floor = _images.disk_floor

owner_uid = compat.owner_uid
check_foundation_bounds = compat.check_foundation_bounds
verify_pod_authority = compat.verify_pod_authority
completed_containers = compat.completed_containers
reserve_receipt = compat.reserve_receipt
save_receipt = compat.save_receipt
FOUNDATION = compat.FOUNDATION
STATIC_PODS = compat.STATIC_PODS
TOKEN_MOUNT_PATH = compat.TOKEN_MOUNT_PATH
TOKEN_PROJECTION = compat.TOKEN_PROJECTION


def install(
    target: Target, journals: list[dict], receipt: dict, path: Path, headroom: Callable[[], None]
) -> tuple[dict, dict, list[dict]]:
    return provider.install(NetworkRun(target, journals, receipt, path, headroom), workloads)


def run_qualification(
    target: Target,
    hostname: str,
    journals: list[dict],
    receipt: dict,
    path: Path,
    headroom: Callable[[], None],
) -> None:
    operations.run_qualification(NetworkRun(target, journals, receipt, path, headroom), hostname)
