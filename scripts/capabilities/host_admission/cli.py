"""Bind the historical physical admission command to the selected provider."""

from src.k8s_infrastructure_provider.host_admission import compat
from src.k8s_infrastructure_provider.host_admission import main as main

read_json = compat.read_json
