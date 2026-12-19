"""Connect the installed command to checkout-specific qualification inputs."""

from importlib import import_module

from src.k8s_infrastructure_provider.network import Command

from ...providers.local_kind.profile import MINIMAL_PROFILE as MINIMAL_PROFILE
from ...providers.local_kind.profile import NETWORK_PROFILES as NETWORK_PROFILES
from ...providers.local_kind.profile import Target as Target
from ...providers.local_kind.profile import configuration as configuration
from .assets import download as download
from .assets import render as render
from .assets import selection as selection
from .qualification import qualify, workloads
from .runtime import operations
from .tls import validate_hostname

main = Command(
    operations,
    validate_hostname,
    workloads,
    lambda *args: import_module(
        "...providers.local_kind.minimal_demo.image_catalog", __package__
    ).verify_rendered_images(*args),
    qualify,
    lambda *args: import_module(
        "...providers.local_kind.minimal_demo.network", __package__
    ).qualify(*args),
).main
