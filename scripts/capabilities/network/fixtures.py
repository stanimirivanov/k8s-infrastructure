"""Select pinned probes for the historical fixture imports."""

from src.k8s_infrastructure_qualification.network import fixtures

from .qualification import workloads as workloads

namespaces = fixtures.namespaces
policies = fixtures.policies
resource = fixtures.resource
routes = fixtures.routes
