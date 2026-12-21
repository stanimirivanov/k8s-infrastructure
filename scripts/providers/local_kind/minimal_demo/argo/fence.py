"""Bind the reviewed fence to the checkout Kubernetes client."""

from src.k8s_infrastructure_provider import minimal_argo

from .....capabilities.delegated_argo import runtime
from ...kubernetes import kube

fence_policy = minimal_argo.compat.fence_policy
operations = minimal_argo.Fence(
    lambda *a, **kw: kube(*a, **kw),
    lambda *a: runtime.read_resources(*a),
)
FENCE_CONFIG = fence_policy.FENCE_CONFIG
ACTIVATION_SECONDS = fence_policy.ACTIVATION_SECONDS
policy_name = fence_policy.policy_name
gitops_policy_name = fence_policy.gitops_policy_name
documents_for = fence_policy.documents_for
read_fence = operations.read_fence
is_closed = operations.is_closed
confirm_admission = operations.confirm_admission
confirm_gitops_frozen = operations.confirm_gitops_frozen
await_admission = operations.await_admission
set_closed = operations.set_closed
