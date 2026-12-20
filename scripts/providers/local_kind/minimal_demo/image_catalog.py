"""Bind the deferred Argo and delegation producers to the selected catalog."""

from importlib import import_module

from src.k8s_infrastructure_provider.image_staging import Catalog

from ....local_kind import ROOT

catalog = Catalog(
    ROOT,
    lambda: import_module(".argo.assets", __package__).required_images(),
    lambda: import_module(".delegation.cli", __package__).probe_images(),
)
expected_images = catalog.expected_images
verify_rendered_images = catalog.verify_rendered_images
