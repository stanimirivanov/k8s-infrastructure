"""Shared resource quantities inputs for provider and installation checks."""

from collections.abc import Iterator
from fractions import Fraction
from itertools import product
from typing import NamedTuple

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
