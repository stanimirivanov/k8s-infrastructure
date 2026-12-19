"""Bind neutral probes to checkout-scoped operations."""

from src.k8s_infrastructure_qualification.network import CURL_PROBE as CURL_PROBE
from src.k8s_infrastructure_qualification.network import Qualification
from src.k8s_infrastructure_qualification.network import one_header as one_header

from ...providers.local_kind.kubernetes import create_identified, kube
from .assets import selection
from .runtime import health, require_profile
from .tls import validate_hostname as validate_hostname

operations = Qualification(
    lambda *args, **kwargs: kube(*args, **kwargs),
    create_identified,
    selection,
    health,
    require_profile,
)
probe = operations.probe
expect_probe = operations.expect_probe
create_fixtures = operations.create_fixtures
traffic = operations.traffic
private_tls = operations.private_tls
tls = operations.tls
qualify = operations.qualify


def wait_condition(target, namespace, kind, name, condition, expected):
    return operations.wait_condition(target, namespace, kind, name, (condition, expected))


workloads = operations.workloads
