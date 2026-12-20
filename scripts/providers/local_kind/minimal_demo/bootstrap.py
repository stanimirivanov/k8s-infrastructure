"""Connect the selected checkout and the image staging route retained until #286."""

import socket as socket
import threading as threading
import time as time
from importlib import import_module

from src.k8s_infrastructure_provider.cold_start import Bootstrap, Command, compat

from ....capabilities.host_admission import policy
from ....local_kind import ROOT as ROOT
from .. import runtime as runtime
from .. import state as state
from ..lifecycle import operations as lifecycle
from .docker import operations as docker

operations = Bootstrap(
    lifecycle,
    runtime.commands,
    docker,
)
command = Command(
    operations,
    lambda *args, **kwargs: import_module(".image_staging", __package__).stage_images(
        *args, **kwargs
    ),
)
admission = policy
host = compat.bootstrap.host
NETWORK_RELEASE_PATH = compat.bootstrap.NETWORK_RELEASE_PATH
validate_request = compat.checks.validate_request
preview = compat.checks.preview
environment = compat.checks.environment
validate_engine = compat.checks.validate_engine
listener_available = compat.checks.listener_available
kernel_metrics = compat.checks.kernel_metrics
artifact_path = compat.checks.artifact_path
verify_journals = compat.checks.verify_journals
tooling_metrics = compat.checks.tooling_metrics
native_process = compat.checks.native_process
peer = compat.checks.peer
option = compat.checks.option
verify_stores = compat.checks.verify_stores
check_allocatable = operations.check_allocatable
write_receipt = compat.bootstrap.write_receipt
run_kind = compat.bootstrap.run_kind
cached_image = operations.cached_image
qualify = operations.qualify
create = operations.create
network_operation = operations.network_operation
network_bootstrap = operations.network_bootstrap
configure_capacity = operations.configure_capacity
node_metrics = operations.node_metrics
_node_metrics = operations._node_metrics
physical_engine = operations.physical_engine
down = operations.down
main = command.main
source_digest = operations.source_digest
