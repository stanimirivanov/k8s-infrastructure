"""Bind the historical database probes imports to the selected packages."""

import time

from src.k8s_infrastructure_qualification.database import ControllerProbes, admission

from .....capabilities.database import runtime as database_runtime
from .....capabilities.database.assets import MANAGER
from .....capabilities.database.qualification import cluster
from .....capabilities.network.qualification import wait_condition
from .....kube.objects import contains, reference
from ...kubernetes import kube
from ...profile import Target
from ...runtime import deadline, remaining_timeout

CERT_VALIDATION_LABEL = admission.CERT_VALIDATION_LABEL
RECOVERY_NAME = admission.RECOVERY_NAME
operations = ControllerProbes(
    lambda *a, **kw: kube(*a, **kw),
    database_runtime.inventory,
    cluster,
    lambda *a: wait_condition(*a),
    remaining_timeout,
    deadline,
    reference,
    contains,
    MANAGER,
)
certificate_admission = operations.certificate_admission
cnpg_admission = operations.cnpg_admission
barman_service_evidence = operations.barman_service_evidence
issuer_evidence = operations.issuer_evidence
certificate_evidence = operations.certificate_evidence
recovery_certificate = operations.recovery_certificate
create_recovery_certificate = operations.create_recovery_certificate

__all__ = [
    "CERT_VALIDATION_LABEL",
    "MANAGER",
    "RECOVERY_NAME",
    "Target",
    "barman_service_evidence",
    "certificate_admission",
    "certificate_evidence",
    "cluster",
    "cnpg_admission",
    "contains",
    "create_recovery_certificate",
    "database_runtime",
    "issuer_evidence",
    "kube",
    "recovery_certificate",
    "reference",
    "remaining_timeout",
    "time",
    "wait_condition",
]
