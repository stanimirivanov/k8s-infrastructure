"""Forward closed-schema checks for historical imports."""

from src.k8s_infrastructure_provider.delegated_argo import compat

forbidden_fields = compat.forbidden_fields
submission_guards = compat.submission_guards
