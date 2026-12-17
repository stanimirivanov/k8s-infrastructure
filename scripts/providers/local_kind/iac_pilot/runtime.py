"""Bind the historical runtime constructor to its reviewed checkout."""

from src.k8s_infrastructure_provider.pilot import compat

from .... import argocd, local_kind

ROOT = local_kind.ROOT
MODULE = ROOT / "clusters/local-kind/iac-pilot"
ADDRESS = compat.ADDRESS
CLUSTER_LABEL = compat.CLUSTER_LABEL
DOCKER_ENDPOINT = compat.DOCKER_ENDPOINT
PACKAGE = compat.PACKAGE
PACKAGE_DIGEST = compat.PACKAGE_DIGEST
PROVIDER = compat.PROVIDER
Target = compat.Target
validate_plan = compat.validate_plan


class Runtime(compat.Runtime):
    """Supply the original checkout and its command and Argo CD adapters."""

    def __init__(self, target: Target, lock: int) -> None:
        super().__init__(target, lock, provider=ROOT, argo=argocd, runner=local_kind.run)
