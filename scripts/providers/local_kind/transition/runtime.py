"""Apply or explicitly recover a bounded foundation transition."""

import time as time

from src.k8s_infrastructure_provider.transition import AfterEffect as AfterEffect
from src.k8s_infrastructure_provider.transition import Transition

from .. import lifecycle as lifecycle
from .. import runtime as runtime
from .. import state as owner
from ..capacity import cli as capacity
from ..profile import Target as Target
from . import private as private
from . import state as store
from .model import FORMAT as FORMAT
from .model import ROLES as ROLES
from .model import TRANSITION_TEST_PROFILE as TRANSITION_TEST_PROFILE

operations = Transition(store.operations, private.operations)
successor_owner = operations.successor_owner
foundation = operations.foundation
bind = operations.bind
preflight = operations.preflight
guarded = operations.guarded
wait_node = operations.wait_node
advance = operations.advance
finalize = operations.finalize
execute = operations.execute
node_ready = operations.node_ready
check_caps = operations.check_caps

__all__ = [
    "FORMAT",
    "ROLES",
    "TRANSITION_TEST_PROFILE",
    "AfterEffect",
    "Target",
    "advance",
    "bind",
    "capacity",
    "check_caps",
    "execute",
    "finalize",
    "foundation",
    "guarded",
    "lifecycle",
    "node_ready",
    "owner",
    "preflight",
    "private",
    "runtime",
    "store",
    "successor_owner",
    "time",
    "wait_node",
]
