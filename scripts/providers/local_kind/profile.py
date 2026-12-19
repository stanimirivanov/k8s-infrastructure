"""Bind consumer profiles to the image and files from this archive."""

from src.k8s_infrastructure_provider.isolated import Profiles, compat
from src.k8s_infrastructure_provider.isolated import RegisteredKindTarget as RegisteredKindTarget
from src.k8s_infrastructure_provider.isolated import Target as Target

from ...local_kind import NODE_IMAGE, ROOT
from ...local_kind import normalize_state_root as normalize_state_root
from .capacity import policy
from .minimal_demo.foundation import kubeadm_configuration

PROFILE = ROOT / "clusters/local-kind/isolated-local/profile.yaml"
MINIMAL_PROFILE = compat.MINIMAL_PROFILE
NETWORK_PROFILES = compat.NETWORK_PROFILES
TRANSITION_TEST_PROFILE = compat.TRANSITION_TEST_PROFILE
PROFILES = compat.PROFILES
LABEL = compat.LABEL
DelegationTarget = compat.DelegationTarget
validate_consumer = compat.validate_consumer
operations = Profiles(ROOT, NODE_IMAGE, policy, kubeadm_configuration)
load_profile = operations.load_profile
scheduler_envelopes = operations.scheduler_envelopes
configuration = operations.configuration
identity = operations.identity
