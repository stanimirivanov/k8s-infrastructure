"""Stop disposable transitions at explicit effect boundaries."""

from src.k8s_infrastructure_qualification.transition import Drill

from ..profile import Target as Target
from ..profile import identity as identity
from . import state as store
from .cli import operations as command
from .model import PREDECESSOR as PREDECESSOR
from .model import ROLES as ROLES
from .model import SUCCESSOR as SUCCESSOR
from .model import SUCCESSORS as SUCCESSORS
from .model import paired as paired
from .model import preview as transition_preview
from .model import validate_request as validate_request

operations = Drill(command)
preview = operations.preview
interrupt = operations.interrupt
main = operations.main
CHECKPOINTS = operations.CHECKPOINTS

__all__ = [
    "CHECKPOINTS",
    "PREDECESSOR",
    "ROLES",
    "SUCCESSOR",
    "SUCCESSORS",
    "Target",
    "identity",
    "interrupt",
    "main",
    "paired",
    "preview",
    "store",
    "transition_preview",
    "validate_request",
]
