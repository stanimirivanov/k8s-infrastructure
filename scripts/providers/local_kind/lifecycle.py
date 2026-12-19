"""Connect the reviewed capacity and network adapters to consumer operations."""

from importlib import import_module

from src.k8s_infrastructure_provider.isolated import Lifecycle, compat

from ...local_kind import ROOT as ROOT
from . import runtime, state
from .profile import MINIMAL_PROFILE as MINIMAL_PROFILE
from .profile import NETWORK_PROFILES as NETWORK_PROFILES
from .profile import TRANSITION_TEST_PROFILE as TRANSITION_TEST_PROFILE
from .profile import Target as Target
from .profile import identity as identity
from .profile import load_profile as load_profile
from .profile import operations as profiles

require_legacy_lifecycle = compat.require_legacy_lifecycle
operations = Lifecycle(
    profiles,
    runtime.operations,
    state.operations,
    lambda target: import_module(".capacity.cli", __package__).configure(target),
    lambda target: import_module("...capabilities.network.runtime", __package__).listener_available(
        target
    ),
    lambda target: import_module("...capabilities.network.runtime", __package__).install(target),
)
owned = operations.owned
observe = operations.observe
source_identity = operations.source_identity
create = operations.create
finish_creation = operations.finish_creation
health = operations.health
ensure = operations.ensure
down = operations.down
