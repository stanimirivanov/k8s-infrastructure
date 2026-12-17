"""Discover laptop targets and preview a kind rehearsal offline."""

from . import _rehearsal as rehearsal
from ._command import main

__all__ = ["main", "rehearsal"]
