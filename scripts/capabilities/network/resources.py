"""Bind staged accounting to the selected kind profile."""

from src.k8s_infrastructure_provider.network import resources as policy

from ...providers.local_kind.profile import Target, scheduler_envelopes

CONTROLLERS = policy.CONTROLLERS
EXTRA_MEMORY = policy.EXTRA_MEMORY
INIT = policy.INIT
MAIN = policy.MAIN
MIB = policy.MIB
ROLE = policy.ROLE
ROLES = policy.ROLES
SYSTEM = policy.SYSTEM
SYSTEM_CPU_LIMIT = policy.SYSTEM_CPU_LIMIT
configure = policy.configure
controllers = policy.controllers
normalized = policy.normalized
pod_bounds = policy.pod_bounds
quantity = policy.quantity
required_images = policy.required_images
resources = policy.resources
roles_for = policy.roles_for
selection = policy.selection
stage_fit_with_envelopes = policy.stage_fit_with_envelopes
rendered_bounds_with_envelopes = policy.rendered_bounds_with_envelopes


def stage_fit(
    target: Target,
    stages: dict[str, dict],
    *,
    next_controller: str | None = None,
    fixtures: dict[str, list[dict]] | None = None,
) -> dict:
    """Apply staged accounting to the kind target's scheduler envelopes."""
    return stage_fit_with_envelopes(
        scheduler_envelopes(target), stages, next_controller=next_controller, fixtures=fixtures
    )


def rendered_bounds(target: Target, documents: list[dict]) -> dict:
    """Validate staged network bounds against the kind target's envelopes."""
    return rendered_bounds_with_envelopes(scheduler_envelopes(target), documents)
