"""Exact scheduler accounting fixtures shared with the optional client comparison."""

import unittest
from decimal import localcontext

from scripts.kube.quantities import quantity
from scripts.providers.local_kind.capacity.policy import (
    AllocatableMismatch,
    envelope,
    verify_allocatable,
)
from scripts.providers.local_kind.profile import PROFILES, load_profile
from tests.fixtures.resource_quantities import examples, scaled_cases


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
