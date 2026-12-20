"""Run fixed node scripts for versioned backups and guarded writes."""

from src.k8s_infrastructure_provider.transition import NodeFiles

from .. import runtime as runtime
from ..capacity.cli import operations as capacity
from ..profile import Target as Target
from .model import digest as digest
from .model import encoded as encoded

operations = NodeFiles(capacity)
read_configuration = capacity.read_configuration
PREFIX = operations.PREFIX
REPAIR_HASH = operations.REPAIR_HASH
PREFLIGHT = operations.PREFLIGHT
BACKUP = operations.BACKUP
WRITE = operations.WRITE
VERIFY_PATHS = operations.VERIFY_PATHS
READ_BACKUP = operations.READ_BACKUP
execute = operations.execute
backup_configuration = operations.backup_configuration
current_hash = operations.current_hash
write = operations.write
repair_hash = operations.repair_hash
