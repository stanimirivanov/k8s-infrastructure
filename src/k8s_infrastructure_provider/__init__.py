"""Public pure helpers for Kubernetes objects."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ._objects import contains as contains
    from ._objects import fingerprint as fingerprint
    from ._objects import reference as reference

__all__ = ["contains", "fingerprint", "reference"]


def __getattr__(name: str) -> object:
    """Load the mapped object helper only for its public API."""
    if name not in __all__:
        raise AttributeError(name)
    from . import _objects

    return getattr(_objects, name)
