"""Bind legacy imports to the selected provider checkout."""

from functools import partial

from src.k8s_infrastructure_provider.resource_metrics import compat, verify_chart

from . import ROOT as ROOT

CHART = ROOT / "charts/resource-metrics"
IMAGE = compat.IMAGE
helm = compat.helm
validate_rendered = compat.validate_rendered
validate = partial(verify_chart, ROOT)
main = partial(compat.chart_main, ROOT)
