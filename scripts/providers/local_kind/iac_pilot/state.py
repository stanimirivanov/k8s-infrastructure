"""Preserve the legacy pilot state imports."""

from src.k8s_infrastructure_provider.pilot import compat

DOCKER_ENDPOINT = compat.DOCKER_ENDPOINT
NAME = compat.NAME
PACKAGE_DIGEST = compat.PACKAGE_DIGEST
Target = compat.Target
check_path = compat.check_path
digest = compat.digest
encoded = compat.encoded
fingerprint = compat.fingerprint
mapping = compat.mapping
private_directory = compat.private_directory
read_file = compat.read_file
store = compat.store
uid = compat.uid
