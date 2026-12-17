"""Operate the Perfeng profile selected by an immutable checkout."""

from . import _compat as compat
from ._lifecycle import Lifecycle

__all__ = ["Lifecycle", "compat"]
