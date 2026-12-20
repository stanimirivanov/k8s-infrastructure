"""Bind the operation-scoped Docker worker to the selected archive."""

import json as json
import shutil as shutil

from src.k8s_infrastructure_provider.bounded_docker import create_node as create_node
from src.k8s_infrastructure_provider.cold_start import DockerAdapter, compat

from ..profile import operations as profiles
from .foundation import operations as foundation

operations = DockerAdapter(profiles, foundation)
policy = operations.policy
intercept = operations.intercept
prepare = operations.prepare
main = operations.main
INSPECT = compat.docker.INSPECT
node_arguments = compat.docker.node_arguments
write_receipt = compat.docker.write_receipt
read_journals = compat.docker.read_journals
recorded_id = compat.docker.recorded_id
forward = compat.docker.forward
