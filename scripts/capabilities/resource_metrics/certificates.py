"""Bind legacy imports to the selected provider checkout."""

from src.k8s_infrastructure_provider.resource_metrics import compat

CA_ANNOTATION = compat.CA_ANNOTATION
OWNER = compat.OWNER
SECRET = compat.SECRET
CSRRefusal = compat.CSRRefusal
decode = compat.decode
public_values = compat.public_values
review_request = compat.review_request
serving_secret = compat.serving_secret
