"""Forward selection and admission calls used by staging until #286."""

from src.k8s_infrastructure_provider.cold_start import Preparation, compat

from .bootstrap import operations as provider

operations = Preparation(provider)
unique_keys = compat.preparation.unique_keys
private_json = compat.preparation.private_json
private_selection = compat.preparation.private_selection
git_output = compat.preparation.git_output
request_for = compat.preparation.request_for
verify_directory = compat.preparation.verify_directory
verify_scope = compat.preparation.verify_scope
physical_id = compat.preparation.physical_id
store_ids = compat.preparation.store_ids
DIGEST = compat.preparation.DIGEST
REVISION = compat.preparation.REVISION
SELECTION_FIELDS = compat.preparation.SELECTION_FIELDS
reviewed_checkout = operations.reviewed_checkout
verify_artifact = operations.verify_artifact
prepare = operations.prepare
prepare_attempt = operations.prepare_attempt
verify_daemon = operations.verify_daemon
observe = operations.observe
