"""Forward the existing cycle command with the selected checkout's operations."""

from src.k8s_infrastructure_provider import runtime as failure
from src.k8s_infrastructure_qualification.argo_cycle import Cycle

from .....capabilities.host_admission.policy import digest
from ... import runtime
from ...profile import MINIMAL_PROFILE, Target
from .. import image_staging, preparation, resource_peaks
from . import cli

main = Cycle(
    staging=image_staging.operations,
    preparation=preparation,
    images=image_staging,
    peaks=resource_peaks,
    runtime=failure,
    digest=digest,
    target=Target,
    profile=MINIMAL_PROFILE,
    delegation_digest=lambda path, target: (
        cli.delegated_argo_config.load_delegation(path, target).digest
    ),
    receipt_path=cli.receipt_path,
    schema=cli.SCHEMA,
    deadline=runtime.deadline,
).main
