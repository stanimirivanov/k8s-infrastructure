"""Replay #257 in the isolated client environment described in dependency-policy.md."""

import unittest
from decimal import DecimalException, localcontext
from importlib import import_module
from importlib.metadata import version

from tests.fixtures.resource_quantities import MAXIMUM, Case, examples, scaled_cases


def candidate(case: Case) -> int | None:
    """Give the client local output checks but no input grammar or suffix allowlist."""
    parse = import_module("kubernetes.utils.quantity").parse_quantity
    try:
        value = parse(case.raw)
        if case.cpu:
            value *= 1000
        if not value.is_finite() or value != value.to_integral_value():
            return None
        if not (0 <= value <= MAXIMUM) or (value == 0 and not case.allow_zero):
            return None
        return int(value)
    except (ValueError, DecimalException):
        return None


class ClientComparison(unittest.TestCase):
    def test_decision_evidence(self) -> None:
        self.assertEqual(version("kubernetes"), "37.0.3")
        with localcontext() as context:
            for precision, table, generated in ((28, 21, 8), (80, 19, 0)):
                context.prec = precision
                limit = Case("9223372036854775807.000000000000001m", True, None)
                self.assertEqual(candidate(limit), MAXIMUM if precision == 28 else None)
                self.assertEqual(candidate(Case("1000m", False, None)), 1)
                for source, expected in ((examples, table), (scaled_cases, generated)):
                    with self.subTest(precision=precision, corpus=source.__name__):
                        disagreements = [c for c in source() if candidate(c) != c.expected]
                        self.assertTrue(all(c.expected is None for c in disagreements))
                        self.assertEqual(len(disagreements), expected, disagreements)
