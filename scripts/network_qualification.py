"""Preserve the original networking qualification imports."""

import sys

from .capabilities.network import qualification as _implementation
from .capabilities.network.qualification import (
    CURL_PROBE,
    create_fixtures,
    expect_probe,
    one_header,
    probe,
    qualify,
    tls,
    traffic,
    validate_hostname,
    wait_condition,
)

__all__ = [
    "CURL_PROBE",
    "create_fixtures",
    "expect_probe",
    "one_header",
    "probe",
    "qualify",
    "tls",
    "traffic",
    "validate_hostname",
    "wait_condition",
]

# Keep the original and relocated imports on the same module state.
sys.modules[__name__] = _implementation
