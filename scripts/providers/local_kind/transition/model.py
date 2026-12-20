"""Validate retained and disposable profile change requests."""

from src.k8s_infrastructure_provider.transition import Review

from ..profile import Target as Target
from ..profile import operations as profiles

operations = Review(profiles)
paired = operations.paired
request_successor = operations.request_successor
validate_request = operations.validate_request
desired_configuration = operations.desired_configuration
preview = operations.preview
FORMAT = operations.FORMAT
PHASES = operations.PHASES
ROLES = operations.ROLES
STAGES = operations.STAGES
PREDECESSOR = operations.PREDECESSOR
SUCCESSOR = operations.SUCCESSOR
SUCCESSORS = operations.SUCCESSORS
TRANSITION_TEST_PROFILE = operations.TRANSITION_TEST_PROFILE
digest = operations.digest
encoded = operations.encoded
machine = operations.machine
