"""Bind a bounded minimal-demo installation to the shared Cilium provider."""

from . import _compat as compat
from ._attempt import NetworkRun
from ._operations import MinimalNetwork

__all__ = ["MinimalNetwork", "NetworkRun", "compat"]
