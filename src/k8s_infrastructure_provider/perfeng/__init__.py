"""Operate the Perfeng profile selected by an immutable checkout."""

from . import _compat as compat
from ._lifecycle import Lifecycle, validate_configuration

__all__ = ["validate_configuration", "Lifecycle", "compat"]
