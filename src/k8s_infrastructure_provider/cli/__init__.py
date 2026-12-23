"""Discover laptop targets and preview disposable selections or kind rehearsals offline."""

from . import _rehearsal as rehearsal
from ._command import main
from ._options import CheckoutParser, delegation_parser

__all__ = ["CheckoutParser", "delegation_parser", "main", "rehearsal"]
