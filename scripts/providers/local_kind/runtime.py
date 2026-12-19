"""Bind the archive runner and timeout to isolated and registered commands."""

import time as time

from src.k8s_infrastructure_provider.isolated import Commands, Runtime, compat

from ...local_kind import COMMAND_TIMEOUT, CommandFailure, run
from .capacity.policy import verify_allocatable as verify_allocatable
from .profile import LABEL as LABEL
from .profile import DelegationTarget as DelegationTarget
from .profile import Target as Target
from .profile import load_profile as load_profile
from .profile import operations as profiles
from .state import read_bounded as read_bounded

NODE_FORMAT = compat.NODE_FORMAT
deadline = compat.deadline
registered_operation = compat.registered_operation
commands = Commands(lambda *args, **kwargs: run(*args, **kwargs), CommandFailure, COMMAND_TIMEOUT)
remaining_timeout = commands.remaining_timeout
command = commands.command
operations = Runtime(profiles, lambda *args, **kwargs: command(*args, **kwargs))
kubectl = operations.kubectl
engine = operations.engine
prerequisites = operations.prerequisites
clusters = operations.clusters
node_identity = operations.node_identity
inspect_node = operations.inspect_node
verify_listener = operations.verify_listener
verify_context = operations.verify_context
incarnation = operations.incarnation
tools = operations.tools
verify_nodes = operations.verify_nodes
read_readiness = operations.read_readiness
check_readiness = operations.check_readiness
