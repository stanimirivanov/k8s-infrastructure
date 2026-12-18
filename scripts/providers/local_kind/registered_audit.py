"""Bind registered qualification and delegation withdrawal to reviewed audit code."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from src.k8s_infrastructure_provider.registered import write_receipt
from src.k8s_infrastructure_qualification import registered_audit as audit

from ...capabilities.database.qualification import get, uid_delete
from ...capabilities.delegated_argo.policy import binding, resource
from ...local_kind import CommandFailure
from . import runtime
from .kubernetes import create_identified, kube
from .minimal_demo.delegation.probe import _token_client
from .minimal_demo.delegation.storage import PROBE_IMAGE
from .profile import LABEL, RegisteredKindTarget

if TYPE_CHECKING:
    from .registered_qualification import QualificationTarget


def _issued_client(target: QualificationTarget | RegisteredKindTarget) -> RegisteredKindTarget:
    if isinstance(target, RegisteredKindTarget):
        return target
    return RegisteredKindTarget(
        target.consumer,
        target.name,
        registration=target.registration,
        kube_system_uid=target.expected_uid,
        provider_revision=target.provider_revision,
        evidence=target.directory,
        kubeconfig=target.path("kubeconfig"),
    )


source: audit.NativeSource[QualificationTarget | RegisteredKindTarget, RegisteredKindTarget] = (
    audit.NativeSource(runtime, _issued_client, get, write_receipt)
)
witness = audit.Witness(
    source,
    kube,
    resource,
    binding,
    create_identified,
    uid_delete,
    _token_client,
    CommandFailure,
    LABEL,
    PROBE_IMAGE,
)
qualify = witness.qualify
collect = partial(audit.collect, source)
approved_scope = audit.approved_scope
audit_scope = audit.audit_scope
verify_capture = audit.verify_capture
AuditScope = audit.AuditScope
_control_plane = source.control_plane
_check_apiserver = source.check_apiserver
_log_snapshot = source.log_snapshot
_read_range = source.read_range
LogSnapshot = audit.compat.LogSnapshot
audit_metrics = audit.compat.audit_metrics
read_private = audit.compat.read_private
_save_capture = write_receipt
_is_uid = audit.compat.is_uid
_timestamp = audit.compat.timestamp
AUDIT_FILE = audit.compat.AUDIT_FILE
POLICY_FILE = audit.compat.POLICY_FILE
AUDIT_FLAGS = audit.compat.AUDIT_FLAGS
MAX_LOG_BYTES = audit.compat.MAX_LOG_BYTES
MAX_SLICE_BYTES = audit.compat.MAX_SLICE_BYTES
