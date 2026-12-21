"""Bind the historical peak command and Argo imports to the selected provider."""

import time as time

from src.k8s_infrastructure_provider.resource_peaks import Command, Sampler, compat

from .. import state as state
from .bootstrap import operations as provider

sampler = Sampler(provider)
main = Command(sampler).main
CPU_FIELDS: dict[str, str] = compat.model.CPU_FIELDS
GIB = compat.model.GIB
IDENTITY_TIMEOUT: int = compat.model.IDENTITY_TIMEOUT
MAX_DURATION_SECONDS = compat.model.MAX_DURATION_SECONDS
MAX_INTERVAL_SECONDS = compat.model.MAX_INTERVAL_SECONDS
MAX_RECEIPT_BYTES: int = compat.model.MAX_RECEIPT_BYTES
MAX_SAMPLES: int = compat.model.MAX_SAMPLES
Measurement = compat.sampling.Measurement
OperationDeadline = compat.sampling.OperationDeadline
RECEIPT_ALLOCATION_MARGIN = compat.model.RECEIPT_ALLOCATION_MARGIN
RECEIPT_FINAL_TIMEOUT = compat.model.RECEIPT_FINAL_TIMEOUT
RECEIPT_SETUP_TIMEOUT: int = compat.model.RECEIPT_SETUP_TIMEOUT
SAMPLING_GRACE: int = compat.model.SAMPLING_GRACE
SCHEMA: str = compat.model.SCHEMA
SECOND: int = compat.model.SECOND
bind = sampler.bind
bootstrap_identity = sampler.bootstrap_identity
cgroup_sample = compat.native.cgroup_sample
check_window = compat.summary.check_window
collect = sampler.collect
counter = compat.native.counter
file_identity = compat.native.file_identity
init_overlap = compat.summary.init_overlap
observe_tooling = compat.native.observe_tooling
operation_limit = compat.sampling.operation_limit
owned_state = sampler.owned_state
preparation_account = compat.cli.preparation_account
read_at = compat.native.read_at
read_cgroup = compat.native.read_cgroup
sample = sampler.sample
summarize = compat.summary.summarize
summarize_attempts = compat.summary.summarize_attempts
summarize_cgroup = compat.summary.summarize_cgroup
tooling_endpoint = compat.native.tooling_endpoint
