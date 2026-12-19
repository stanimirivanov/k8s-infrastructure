"""Keep both historical import paths on the selected TLS implementation."""

import sys

from src.k8s_infrastructure_qualification.network import tls

fixture_certificate = tls.fixture_certificate
rejection = tls.rejection
request = tls.request
validate_hostname = tls.validate_hostname
wrong_host_rejection = tls.wrong_host_rejection

sys.modules[__name__] = tls
