"""Bind the deferred Argo and delegation producers to the selected catalog."""

from importlib import import_module

from src.k8s_infrastructure_provider.image_staging import Catalog
from src.k8s_infrastructure_provider.minimal_argo import required_images

from ....local_kind import ROOT

catalog = Catalog(
    ROOT,
    required_images,
    lambda: import_module(".delegation.cli", __package__).probe_images(),
)
expected_images = catalog.expected_images
verify_rendered_images = catalog.verify_rendered_images
