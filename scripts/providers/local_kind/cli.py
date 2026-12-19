"""Serve the existing consumer command from the bound provider."""

from src.k8s_infrastructure_provider.isolated import Provider

from . import lifecycle
from .capacity.policy import POLICY as POLICY
from .capacity.policy import envelope as envelope
from .profile import MINIMAL_PROFILE as MINIMAL_PROFILE
from .profile import PROFILES as PROFILES
from .profile import TRANSITION_TEST_PROFILE as TRANSITION_TEST_PROFILE
from .profile import Target as Target
from .profile import configuration as configuration
from .profile import load_profile as load_profile

operations = Provider(lifecycle.operations)
preview = operations.preview
main = operations.main
