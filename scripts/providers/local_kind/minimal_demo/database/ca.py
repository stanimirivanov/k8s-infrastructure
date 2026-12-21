"""Bind the historical database ca imports to the selected packages."""

from src.k8s_infrastructure_qualification.database import admission

from ... import runtime as consumer_runtime
from ...kubernetes import kube
from ...profile import LABEL, MINIMAL_PROFILE, Target
from .probes import operations

INJECT_APISERVER_CA = admission.INJECT_APISERVER_CA
probe_ca_injection = operations.probe_ca_injection

__all__ = [
    "INJECT_APISERVER_CA",
    "LABEL",
    "MINIMAL_PROFILE",
    "Target",
    "consumer_runtime",
    "kube",
    "probe_ca_injection",
]
