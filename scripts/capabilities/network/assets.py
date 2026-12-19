"""Select this archive's network declarations and bounded worker."""

import json as json
import subprocess as subprocess

import yaml as yaml

from src.k8s_infrastructure_provider.assets import GATEWAY_CRDS as GATEWAY_CRDS
from src.k8s_infrastructure_provider.assets import compat as compat
from src.k8s_infrastructure_provider.assets import network_assets as network_assets
from src.k8s_infrastructure_provider.assets import validate_network_pins as validate_network_pins
from src.k8s_infrastructure_provider.assets import verify_network_asset
from src.k8s_infrastructure_provider.network import Assets
from src.k8s_infrastructure_provider.network import compat as network

from ...local_kind import ROOT
from ...providers.local_kind.profile import scheduler_envelopes

verified = verify_network_asset
DIRECTORY = ROOT / "clusters/local-kind/isolated-network-local"
RELEASE_FILE = DIRECTORY / "releases.json"
operations = Assets(ROOT, lambda: RELEASE_FILE, scheduler_envelopes)
selection = operations.selection
values_configuration = operations.values_configuration
download = operations.download
download_bounded = operations.download_bounded
labels = operations.labels
render = operations.render
download_worker = operations.download_worker
MANAGER = network.MANAGER
OWNER = network.OWNER
SELECTION_LABEL = network.SELECTION_LABEL
ownership_labels = network.ownership_labels
validate_rendered = network.validate_rendered
