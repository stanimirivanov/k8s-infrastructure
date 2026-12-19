"""Connect the disposable Workflow proof to the selected target."""

import time as time
from functools import partial

from src.k8s_infrastructure_provider import Readiness
from src.k8s_infrastructure_qualification.delegated_argo import FIXTURE as FIXTURE
from src.k8s_infrastructure_qualification.delegated_argo import WORKFLOW as WORKFLOW
from src.k8s_infrastructure_qualification.delegated_argo import Qualification
from src.k8s_infrastructure_qualification.delegated_argo import submission as submission

from ...providers.local_kind import runtime
from ...providers.local_kind.profile import Target as Target
from .config import Delegation as Delegation
from .config import selection
from .policy import resource as resource
from .runtime import health, kube

operations = Qualification(
    lambda *a, **kw: kube(*a, **kw),
    health,
    lambda target: Readiness(partial(kube, target), runtime.deadline),
    lambda: selection()["workflows"]["version"],
)


def access(target, user, namespace, group, name, verb):
    """Preserve historical keyword arguments for authorization reviews."""
    return operations.access(target, user, namespace, (group, name, verb))


admission_checks = operations.admission_checks
permission_checks = operations.permission_checks
qualify = operations.qualify
qualify_owner_workflow = operations.qualify_owner_workflow
wait_workflow = operations.wait_workflow
