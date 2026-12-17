"""Run the legacy laptop rehearsal with explicit checkout dependencies."""

from . import _compat as compat
from ._lifecycle import main
from ._runtime import Argo

__all__ = ["Argo", "main", "compat"]
