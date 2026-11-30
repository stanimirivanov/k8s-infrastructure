"""Parse observed Kubernetes CPU and memory quantities."""

from __future__ import annotations

import re
from decimal import Decimal, localcontext


def quantity(value: object, *, cpu: bool = False, allow_zero: bool = False) -> int:
    """Return a bounded quantity in CPU millicores or memory bytes.

    Zero requires explicit permission. Raise ValueError for malformed
    input, unsupported units, fractional results or signed 64-bit
    overflow.
    """
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Invalid node resource quantity")
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([a-zA-Z]*)", value)
    if match is None:
        raise ValueError("Invalid node resource quantity")
    number, suffix = match.groups()
    units = (
        {"": 1000, "m": 1, "u": Decimal("0.001"), "n": Decimal("0.000001")}
        if cpu
        else {
            "": 1,
            "Ki": 1024,
            "Mi": 1024**2,
            "Gi": 1024**3,
            "Ti": 1024**4,
            "k": 1000,
            "M": 1000**2,
            "G": 1000**3,
            "T": 1000**4,
        }
    )
    if suffix not in units:
        raise ValueError("Unsupported node resource quantity unit")
    with localcontext() as context:
        # Keep unit scaling exact for values up to 40 characters.
        context.prec = 80
        result = Decimal(number) * units[suffix]
    if (
        result != result.to_integral_value()
        or result < 0
        or (result == 0 and not allow_zero)
        or result > 2**63 - 1
    ):
        raise ValueError("Invalid or inexact node resource quantity")
    return int(result)
