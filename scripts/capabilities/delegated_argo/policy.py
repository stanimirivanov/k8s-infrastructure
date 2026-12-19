"""Forward reviewed grants used by registered and minimal-demo callers."""

from src.k8s_infrastructure_provider.delegated_argo import Delegation as Delegation
from src.k8s_infrastructure_provider.delegated_argo import compat

admission = compat.admission
binding = compat.binding
delegated_roles = compat.delegated_roles
labels = compat.labels
resource = compat.resource
rule = compat.rule
stamp = compat.stamp
submission_guards = compat.submission_guards
