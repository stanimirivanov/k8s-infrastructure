"""Bind historical Workflows imports to the selected provider checkout."""

from pathlib import Path

from src.k8s_infrastructure_provider.argo_workflows import Workflows
from src.k8s_infrastructure_provider.assets import compat
from src.k8s_infrastructure_provider.assets import download_manifest as download_manifest
from src.k8s_infrastructure_provider.assets import validate_manifest as validate_manifest

from ... import local_kind as local_kind

ROOT = Path(__file__).resolve().parents[3]
_workflows = Workflows(ROOT, local_kind)
ADDON = _workflows.addon
NAMESPACE = _workflows.namespace
CRDS = compat.CRDS
KINDS = compat.KINDS
MAX_MANIFEST_BYTES = compat.MAX_MANIFEST_BYTES
load_selection = _workflows.load_selection
validate_namespace = _workflows.validate_namespace
validate_live_namespace = _workflows.validate_live_namespace
kubectl = _workflows.kubectl
namespace_command = _workflows.namespace_command
commands = _workflows.commands
execute = _workflows.execute
main = _workflows.main
