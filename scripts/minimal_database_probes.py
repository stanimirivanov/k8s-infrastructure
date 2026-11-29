"""Preserve the original minimal-demo admission and issuance probes."""

import sys

from .providers.local_kind.minimal_demo.database import probes as _implementation
from .providers.local_kind.minimal_demo.database.probes import (
    CERT_VALIDATION_LABEL,
    MANAGER,
    RECOVERY_NAME,
    Target,
    barman_service_evidence,
    certificate_admission,
    certificate_evidence,
    cluster,
    cnpg_admission,
    contains,
    create_recovery_certificate,
    database_runtime,
    issuer_evidence,
    kube,
    recovery_certificate,
    reference,
    remaining_timeout,
    time,
    wait_condition,
)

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

# Keep legacy and grouped imports on the same module state.
sys.modules[__name__] = _implementation
