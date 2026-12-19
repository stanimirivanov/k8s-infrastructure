"""Wire database commands to this archive's delegation and minimal-demo inputs."""

from importlib import import_module

from src.k8s_infrastructure_provider.database import Command

from ...providers.local_kind.profile import Target as Target
from ..delegated_argo.config import load_delegation
from .assets import CONTROLLERS as CONTROLLERS
from .assets import download as download
from .assets import render as render
from .assets import selection as selection
from .assets import storage_class as storage_class
from .policy import operations
from .qualification import qualify

main = Command(
    operations,
    lambda path, target: load_delegation(path, target).database_namespaces,
    qualify,
    lambda *args: import_module(
        "...providers.local_kind.minimal_demo.database.qualification", __package__
    ).qualify(*args),
    lambda groups: import_module(
        "...providers.local_kind.minimal_demo.database.resources", __package__
    ).required_images(groups),
    lambda *args: import_module(
        "...providers.local_kind.minimal_demo.image_catalog", __package__
    ).verify_rendered_images(*args),
    lambda *args: import_module(
        "...providers.local_kind.minimal_demo.database.resources", __package__
    ).rendered_bounds(*args),
).main
