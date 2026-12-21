"""Manage a bounded minimal Argo installation with the shared delegated overlays."""

from __future__ import annotations

from . import _compat as compat
from ._command import Command
from ._fence import Fence, documents_for
from ._inventory import required_images
from ._lifecycle import Lifecycle

__all__ = ["Command", "Lifecycle", "Fence", "compat", "documents_for", "required_images"]
