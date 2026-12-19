"""Expose the registered checkout selection at its historical import path."""

from src.k8s_infrastructure_provider.database import compat

STORAGE_CLASS = compat.STORAGE_CLASS
STORAGE_SETTINGS = compat.STORAGE_SETTINGS
CHECKOUT_SUT = compat.CHECKOUT_SUT
release_selection = compat.release_selection
checkout_selection = compat.checkout_selection
preview = compat.preview
