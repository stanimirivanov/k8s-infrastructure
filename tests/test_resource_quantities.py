"""Exact scheduler accounting fixtures shared with the optional client comparison."""

import unittest
from collections.abc import Iterator
from decimal import localcontext
from fractions import Fraction
from itertools import product
from typing import NamedTuple

from scripts.kube.quantities import quantity
from scripts.providers.local_kind.capacity.policy import (
    AllocatableMismatch,
    envelope,
    verify_allocatable,
)
from scripts.providers.local_kind.profile import PROFILES, load_profile

MAXIMUM = 2**63 - 1
PRECISE = "1.00000000000000000000000000000000001"


class Case(NamedTuple):
    raw: object
    cpu: bool
    expected: int | None
    allow_zero: bool = False


def examples() -> Iterator[Case]:
    """Include observed machine capacity and valid Kubernetes inputs outside local policy."""
    yield Case("16155204Ki", False, 16542928896)
    yield Case("4", True, 4000)
    yield Case("1.75", True, 1750)
    yield Case("1750000000n", True, 1750)
    yield Case("0.5Gi", False, 2**29)
    yield Case("1n", True, None)
    yield Case("0.1Ki", False, None)
    yield Case("1Mi", True, None)
    yield Case("1000m", False, None)
    yield Case("1Pi", False, None)
    yield Case("1K", False, None)
    yield Case(PRECISE + "m", True, None)
    yield Case(PRECISE + "Mi", False, None)
    for cpu, suffix in ((False, ""), (True, "m")):
        yield Case(str(MAXIMUM) + suffix, cpu, MAXIMUM)
        yield Case(str(MAXIMUM + 1) + suffix, cpu, None)
        yield Case("1".zfill(40 - len(suffix)) + suffix, cpu, 1)
        yield Case("1".zfill(41 - len(suffix)) + suffix, cpu, None)
        yield Case("0" + suffix, cpu, 0, True)
        yield Case("0" + suffix, cpu, None)
        for raw in (None, True, 1, "", "-1", "+1", " 1", "1e3", ".5", "1.", "NaN", "1GiB"):
            yield Case(raw, cpu, None)


def scaled_cases() -> Iterator[Case]:
    """Generate exact, just-below and just-above quantities using rational arithmetic."""
    for cpu, units in (
        (True, {"": 1000, "m": 1, "u": Fraction(1, 1000), "n": Fraction(1, 10**6)}),
        (
            False,
            {
                "": 1,
                "Ki": 2**10,
                "Mi": 2**20,
                "Gi": 2**30,
                "Ti": 2**40,
                "k": 10**3,
                "M": 10**6,
                "G": 10**9,
                "T": 10**12,
            },
        ),
    ):
        for suffix, scale in units.items():
            for integer, places, step in product(
                (1, 1750, 10**6, 2**53 + 1, MAXIMUM), (1, 3, 9, 15), (-1, 0, 1)
            ):
                digits = integer * 10**places + step
                whole, tail = divmod(digits, 10**places)
                raw = f"{whole}.{tail:0{places}d}{suffix}"
                result = Fraction(digits, 10**places) * scale
                exact = result.denominator == 1 and 0 < result <= MAXIMUM
                yield Case(raw, cpu, int(result) if exact else None)


class QuantityTests(unittest.TestCase):
    def test_exact_units_are_independent_of_caller_precision(self) -> None:
        with localcontext() as context:
            context.prec = 6
            for case in (*examples(), *scaled_cases()):
                with self.subTest(case=case):
                    if case.expected is None:
                        with self.assertRaises(ValueError):
                            quantity(case.raw, cpu=case.cpu, allow_zero=case.allow_zero)
                    else:
                        actual = quantity(case.raw, cpu=case.cpu, allow_zero=case.allow_zero)
                        self.assertIs(type(actual), int)
                        self.assertEqual(actual, case.expected)

    def test_published_envelopes_match_exact_observations_only(self) -> None:
        # Docker CPUs and GiB -> Pod millicores and MiB, independent of host size.
        published = {
            (1, 2): (750, 1436),
            (2, 4): (1750, 3484),
            (2, 5): (1750, 4508),
            (2, 8): (1750, 7580),
            (4, 6): (3750, 5532),
            (4, 14): (3750, 13724),
        }
        for profile in PROFILES:
            for role, budget in load_profile(name=profile)["nodes"].items():
                with self.subTest(profile=profile, role=role):
                    gib, remainder = divmod(budget["memoryBytes"], 2**30)
                    self.assertEqual(remainder, 0)
                    cpu, memory = published[budget["cpus"], gib]
                    expected = {"cpuMillicores": cpu, "memoryBytes": memory * 2**20}
                    self.assertEqual(envelope(budget), expected)
                    capacity = {"cpu": "4", "memory": "16155204Ki"}
                    observed = {"cpu": f"{cpu}m", "memory": f"{memory}Mi", "pods": "110"}
                    status = {"capacity": capacity, "allocatable": observed}
                    self.assertEqual(
                        verify_allocatable(status, budget)["schedulerEnvelope"], expected
                    )
                    for key, wrong in (("cpu", f"{cpu + 1}m"), ("memory", str(memory * 2**20 - 1))):
                        with self.assertRaises(AllocatableMismatch):
                            verify_allocatable(
                                {**status, "allocatable": observed | {key: wrong}}, budget
                            )
