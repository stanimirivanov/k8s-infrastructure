"""Bind the original command to the selected authority and explicit probe."""

from src.k8s_infrastructure_provider.delegated_argo import Command

from ...providers.local_kind.profile import PROFILES as PROFILES
from ...providers.local_kind.profile import Target as Target
from .config import download_assets as download_assets
from .config import load_delegation as load_delegation
from .config import selection as selection
from .qualification import qualify
from .runtime import operations

main = Command(operations, qualify).main
