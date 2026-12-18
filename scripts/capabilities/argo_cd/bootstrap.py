"""Bind Environment's literal selection to the reviewed controller installation."""

from functools import partial
from pathlib import Path

from src.k8s_infrastructure_provider.argo_cd import Bootstrap

from ... import local_kind
from ...argocd import ACTIONS, NAMESPACE, OWNER
from . import status as status

ROOT = Path(__file__).resolve().parents[3]
_installation = Bootstrap(
    ROOT,
    NAMESPACE,
    OWNER,
    local_kind.CONTEXT,
    lambda command: local_kind.run(command),
    lambda state: local_kind.execute("health", state),
)
BOOTSTRAP = _installation.BOOTSTRAP
LEGACY_OWNER = _installation.LEGACY_OWNER
load_yaml = _installation.load_yaml
argocd_version = _installation.argocd_version
validate_namespace = _installation.validate_namespace
validate_configuration = _installation.validate_configuration
kubectl = _installation.kubectl
namespace_command = _installation.namespace_command
apply_command = _installation.apply_command
validate_live_namespace = _installation.validate_live_namespace
commands = _installation.commands
execute = _installation.execute
main = partial(_installation.main, actions=ACTIONS)
