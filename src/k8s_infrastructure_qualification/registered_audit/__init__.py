"""Witness and collect native evidence on a locked registered target."""

from . import _compat as compat
from ._evidence import approved_scope, collect
from ._projection import verify_capture
from ._scope import AuditScope, audit_scope
from ._source import NativeSource
from ._witness import Witness

__all__ = [
    "AuditScope",
    "audit_scope",
    "verify_capture",
    "approved_scope",
    "NativeSource",
    "Witness",
    "collect",
    "compat",
]
