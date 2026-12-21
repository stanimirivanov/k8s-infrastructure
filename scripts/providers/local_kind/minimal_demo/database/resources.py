"""Bind the historical database resources imports to the selected packages."""

from src.k8s_infrastructure_provider.minimal_database import resources as policy
from src.k8s_infrastructure_provider.network import resources as ledger

from .....capabilities.network import resources as network
from .....capabilities.network.fixtures import workloads
from ...profile import Target, scheduler_envelopes

STARTUP = policy.STARTUP
controllers = policy.controllers
required_images = policy.required_images
budget = policy.Budget(scheduler_envelopes, workloads, ledger)
stage_fit = budget.stage_fit
rendered_bounds = budget.rendered_bounds

__all__ = [
    "STARTUP",
    "Target",
    "controllers",
    "network",
    "rendered_bounds",
    "required_images",
    "stage_fit",
    "workloads",
]
