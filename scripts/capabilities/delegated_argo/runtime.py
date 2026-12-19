"""Bind controller operations to the selected lifecycle, assets and kubectl."""

from src.k8s_infrastructure_provider import contains as contains
from src.k8s_infrastructure_provider import fingerprint as fingerprint
from src.k8s_infrastructure_provider import reference as reference
from src.k8s_infrastructure_provider.delegated_argo import Authority, compat
from src.k8s_infrastructure_provider.delegated_argo import Delegation as Delegation

from ...providers.local_kind import lifecycle as consumer_lifecycle
from ...providers.local_kind import runtime
from ...providers.local_kind.kubernetes import kube
from ...providers.local_kind.profile import NETWORK_PROFILES as NETWORK_PROFILES
from ...providers.local_kind.profile import Target as Target
from ..database.policy import operations as database
from .config import download_assets as download_assets
from .config import operations as assets
from .config import selection as selection
from .render import operations as renderer
from .render import render as render

consumer_runtime = runtime
FIELD_MANAGER = compat.FIELD_MANAGER
LABEL = compat.LABEL
verify_ownership = compat.verify_ownership
verify_security = compat.verify_security

operations = Authority(
    assets, renderer, consumer_lifecycle.operations, database, lambda *a, **kw: kube(*a, **kw)
)
apply = operations.apply
health = operations.health
inventory = operations.inventory
namespaces_delegated = operations.namespaces_delegated
observe = operations.observe
read_resources = operations.read_resources
remove = operations.remove
verify_admission = operations.verify_admission
write = operations.write
