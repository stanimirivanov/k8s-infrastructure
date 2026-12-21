"""Retain the original peak evidence callers with the selected profile."""

from src.k8s_infrastructure_qualification import minimal_argo

from .....kube.quantities import quantity
from ...profile import load_profile
from .. import resource_peaks
from ..peak_observation import ATTEMPT_LIMIT

Qualification = minimal_argo.Qualification
evidence = minimal_argo.Evidence(resource_peaks, ATTEMPT_LIMIT, load_profile, quantity)
peak_records = evidence.peak_records
check_sampling = evidence.check_sampling
check_sample_counters = evidence.check_sample_counters
valid_counter = evidence.valid_counter
assess = evidence.assess
complete_tooling_charge = evidence.complete_tooling_charge
initializer_peaks = evidence.initializer_peaks
controller_coverage = evidence.controller_coverage
live_rows = evidence.live_rows
