"""Check exact CPU and memory units and retained quantity imports."""

import unittest

from scripts.kube.quantities import quantity


class KubernetesQuantityTests(unittest.TestCase):
    def test_legacy_imports_expose_the_shared_parser(self) -> None:
        from scripts.network_resources import quantity as network_quantity
        from scripts.node_capacity import quantity as capacity_quantity

        self.assertIs(capacity_quantity, quantity)
        self.assertIs(network_quantity, quantity)

    def test_cpu_quantities_are_exact_millicores(self) -> None:
        for value, expected in (
            ("1.75", 1750),
            ("1750m", 1750),
            ("1750000u", 1750),
            ("1750000000n", 1750),
            ("9223372036854775.807", 9_223_372_036_854_775_807),
        ):
            with self.subTest(value=value):
                self.assertEqual(quantity(value, cpu=True), expected)

    def test_memory_quantities_are_exact_bytes(self) -> None:
        for value, expected in (
            ("9007199254740993", 9_007_199_254_740_993),
            ("1.5Ki", 1536),
            ("0.5Mi", 524288),
            ("0.5Gi", 536870912),
            ("0.5Ti", 549_755_813_888),
            ("1.001k", 1001),
            ("0.5M", 500000),
            ("0.5G", 500_000_000),
            ("0.5T", 500_000_000_000),
        ):
            with self.subTest(value=value):
                self.assertEqual(quantity(value), expected)

    def test_zero_requires_explicit_permission(self) -> None:
        for value, cpu in (("0", False), ("0.0Mi", False), ("0", True), ("0m", True)):
            with self.subTest(value=value, cpu=cpu):
                self.assertEqual(quantity(value, cpu=cpu, allow_zero=True), 0)
                with self.assertRaises(ValueError):
                    quantity(value, cpu=cpu)

    def test_invalid_unsupported_and_inexact_values_are_rejected(self) -> None:
        for value, cpu in (
            (True, False),
            (1, True),
            (None, False),
            ("", False),
            (" 1", True),
            ("-1", False),
            ("NaN", True),
            ("1e3", False),
            ("0" * 40 + "1", False),
            ("1Gi", True),
            ("1m", False),
            ("1n", True),
            ("1.00000000000000000000000000000000001", False),
            ("9223372036854775808", False),
            ("9223372036854775.808", True),
        ):
            with self.subTest(value=value, cpu=cpu), self.assertRaises(ValueError):
                quantity(value, cpu=cpu, allow_zero=True)
