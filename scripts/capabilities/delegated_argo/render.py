"""Bind the minimal-demo lifecycle fence to the reviewed renderer."""

from importlib import import_module

from src.k8s_infrastructure_provider import reference as reference
from src.k8s_infrastructure_provider.assets import shared_argo_apis as shared_argo_apis
from src.k8s_infrastructure_provider.delegated_argo import Delegation as Delegation
from src.k8s_infrastructure_provider.delegated_argo import Renderer, compat

from .config import selection as selection

admission = compat.admission
binding = compat.binding
controllers = compat.controllers
delegated_roles = compat.delegated_roles
labels = compat.labels
resource = compat.resource
stamp = compat.stamp
LABEL = compat.LABEL

operations = Renderer(
    lambda delegation: import_module(
        "...providers.local_kind.minimal_demo.argo.fence", __package__
    ).documents_for(delegation)
)
render = operations.render
