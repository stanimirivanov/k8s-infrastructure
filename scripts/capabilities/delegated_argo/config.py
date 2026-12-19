"""Bind public delegation and reviewed releases to the selected checkout."""

from src.k8s_infrastructure_provider.assets import compat as assets
from src.k8s_infrastructure_provider.assets import parse_delegated_asset
from src.k8s_infrastructure_provider.delegated_argo import Assets, compat
from src.k8s_infrastructure_provider.delegated_argo import Delegation as Delegation
from src.k8s_infrastructure_provider.delegated_argo import load_delegation as load_delegation

from ...local_kind import ROOT
from ...providers.local_kind.profile import Target as Target
from ...providers.local_kind.state import read_bounded as read_bounded

parse_asset = parse_delegated_asset
labels = compat.labels
OWNER = compat.OWNER
LABEL = compat.LABEL
SELECTION_PATH = compat.SELECTION_PATH

MAX_BYTES = assets.MANIFEST_MAX_BYTES
SELECTION = ROOT / SELECTION_PATH
operations = Assets(lambda: SELECTION)
selection = operations.selection
download_assets = operations.download_assets
