"""Bind stage-images and the Argo cycle to the same selected provider."""

from functools import partial

from src.k8s_infrastructure_provider.image_staging import Staging, compat

from .bootstrap import operations as provider
from .image_catalog import catalog
from .resource_peaks import operation_limit

operations = Staging(provider, catalog, operation_limit)
stage_images = operations.stage_images
Attempt = compat.Attempt
UID = compat.UID
private_directory = compat.private_directory
receipt_object = compat.receipt_object
stage_binding = partial(compat.stage_binding, provider)
prepared_attempt = partial(compat.prepared_attempt, provider)
verify_live = partial(compat.verify_live, provider)
