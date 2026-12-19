"""Keep retained transition checks on the consumer state path."""

from src.k8s_infrastructure_provider.isolated import OwnerFiles, State, compat

from .profile import Target as Target
from .profile import configuration as configuration
from .profile import identity as identity
from .profile import operations as profiles
from .transition import state as transition

FIELDS = OwnerFiles.fields
PHASES = OwnerFiles.phases
read_bounded = compat.read_bounded
operations = State(profiles, transition.reject_pending)
reserve = operations.reserve
load = operations.load
save = operations.save
