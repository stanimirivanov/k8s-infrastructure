"""Run physical host admission through its original module command."""

import sys

from .capabilities.host_admission import cli as _implementation
from .capabilities.host_admission.cli import (
    main,
    read_json,
)

__all__ = [
    "main",
    "read_json",
]

if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Keep legacy and relocated imports on the same module state.
    sys.modules[__name__] = _implementation
