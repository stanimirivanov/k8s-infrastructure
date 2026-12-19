"""Bind the registered launcher to checkout assets, owner checks and qualification."""

from src.k8s_infrastructure_provider.database import Checkout
from src.k8s_infrastructure_provider.database import Selection as Selection
from src.k8s_infrastructure_qualification.database import Checkout as Proof

from ...capabilities.database import qualification as probes
from ...capabilities.database import runtime as database
from ...capabilities.network.assets import RELEASE_FILE as NETWORK_RELEASE_FILE
from .minimal_demo.database.probes import cnpg_admission
from .minimal_demo.network import owner_uid
from .runtime import remaining_timeout

provider = Checkout(database.operations, NETWORK_RELEASE_FILE, remaining_timeout)
operations = Proof(provider, probes.operations, cnpg_admission, owner_uid)
prepare = provider.prepare
storage_capacity = provider.storage_capacity
require_vacant = operations.require_vacant
verify_installed = operations.verify_installed
controller_placement = operations.controller_placement
postgres_fixture = operations.postgres_fixture
verify_fixtures = operations.verify_fixtures
qualify = operations.qualify
