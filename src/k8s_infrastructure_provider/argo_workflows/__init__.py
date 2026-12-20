"""Operate the namespace-scoped Workflows pilot on the selected kind checkout."""

from ._namespace import declared as validate_namespace
from ._operator import Workflows, load_selection

__all__ = ["load_selection", "validate_namespace", "Workflows"]
