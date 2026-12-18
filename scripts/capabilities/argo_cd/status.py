"""Preserve the historical status imports and bind the selected kind runner."""

from src.k8s_infrastructure_provider.argo_cd import Controllers
from src.k8s_infrastructure_provider.rollout import compat
from src.k8s_infrastructure_provider.rollout import workload_summary as workload_summary

from ... import local_kind

TOKEN = compat.TOKEN
URL_CREDENTIALS = compat.URL_CREDENTIALS
compact_message = compat.compact_message
mapping = compat.mapping
pod_summary = compat.pod_summary

_controllers = Controllers(lambda command: local_kind.run(command))
ROLLOUT_TIMEOUT = _controllers.ROLLOUT_TIMEOUT
DEPLOYMENTS = _controllers.DEPLOYMENTS
STATEFULSETS = _controllers.STATEFULSETS
rollout_commands = _controllers.rollout_commands
diagnostic_json = _controllers.diagnostic_json
workload_diagnostics = _controllers.workload_diagnostics
wait_for_workload = _controllers.wait_for_workload
wait_for_argocd = _controllers.wait_for_argocd
