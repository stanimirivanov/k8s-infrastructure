"""Review delegated Argo authority and install scoped controllers."""

from . import _compat as compat
from ._assets import Assets
from ._cli import Command
from ._delegation import Delegation, load_delegation
from ._operations import Authority
from ._render import Renderer

__all__ = ["compat", "Delegation", "load_delegation", "Assets", "Renderer", "Authority", "Command"]
