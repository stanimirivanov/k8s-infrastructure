"""Manage the private transition journal and target lock."""

from src.k8s_infrastructure_provider import records
from src.k8s_infrastructure_provider.transition import Journal

from ..profile import Target as Target
from .model import operations as review

operations = Journal(review)
sync_directory = records.sync_directory
FORMAT = review.FORMAT
PHASES = review.PHASES
ROLES = review.ROLES
STAGES = review.STAGES
digest = review.digest
encoded = review.encoded
validate_request = review.validate_request
reject_pending = operations.reject_pending
locked = operations.locked
load = operations.load
save = operations.save
read = operations.read
exists = operations.exists
exclusive = operations.exclusive
replace = operations.replace
