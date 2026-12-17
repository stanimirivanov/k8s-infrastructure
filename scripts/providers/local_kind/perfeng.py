"""Bind Environment's archive literals to the reviewed provider implementation."""

import subprocess as subprocess
import time as time
from functools import partial
from pathlib import Path

from src.k8s_infrastructure_provider import LocalKind as LocalKind
from src.k8s_infrastructure_provider import runtime
from src.k8s_infrastructure_provider.perfeng import Lifecycle, compat

from ...local_kind import ACTIONS, COMMAND_TIMEOUT, NAME, NODE_IMAGE

ROOT = Path(__file__).resolve().parents[3]
CONTEXT = f"kind-{NAME}"
CommandFailure = runtime.CommandFailure
kubectl_denial = runtime.kubectl_denial
run = runtime.CommandRunner(COMMAND_TIMEOUT)
PROGRESS_INTERVAL = run.progress_interval
_lifecycle = Lifecycle(ROOT, NAME, NODE_IMAGE, run)
PROFILE = _lifecycle.profile
check_nodes = compat.check_nodes
normalize_state_root = compat.normalize_state_root
kubeconfig = compat.kubeconfig
load_profile = _lifecycle.load_profile
commands = _lifecycle.commands
verify_context = _lifecycle.verify_context
verify_local_docker = _lifecycle.verify_local_docker
execute = _lifecycle.execute
ensure = _lifecycle.ensure
main = partial(_lifecycle.main, actions=ACTIONS)
