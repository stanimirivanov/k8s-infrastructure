"""Bind database assets and worker to the selected checkout."""

import json as json

import yaml as yaml

from src.k8s_infrastructure_provider.assets import compat, parse_database_asset
from src.k8s_infrastructure_provider.database import Assets
from src.k8s_infrastructure_provider.database import compat as database

from ...local_kind import ROOT

MAX_BYTES = compat.MANIFEST_MAX_BYTES
parse = parse_database_asset
RELEASE_PATH = database.RELEASE_PATH
STORAGE_CLASS = database.STORAGE_CLASS
MANAGER = database.MANAGER
CONTROLLERS = database.CONTROLLERS
RELEASE_FILE = ROOT / RELEASE_PATH
operations = Assets(ROOT, lambda: RELEASE_FILE)
selection = operations.selection
download = operations.download
download_bounded = operations.download_bounded
labels = operations.labels
render = operations.render
storage_class = operations.storage_class
download_worker = operations.download_worker
