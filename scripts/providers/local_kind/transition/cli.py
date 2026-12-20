"""Operate a reviewed retained profile transition."""

from src.k8s_infrastructure_provider.transition import Command

from ..profile import Target as Target
from ..profile import identity as identity
from .model import PREDECESSOR as PREDECESSOR
from .model import SUCCESSOR as SUCCESSOR
from .model import SUCCESSORS as SUCCESSORS
from .model import paired as paired
from .model import preview as preview
from .runtime import operations as transition
from .state import read as read

operations = Command(transition)
main = operations.main
