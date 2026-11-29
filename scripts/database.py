"""Run the database capability through its original module command."""

import sys

from .capabilities.database import cli as _implementation
from .capabilities.database.cli import (
    CONTROLLERS,
    Target,
    download,
    main,
    render,
    selection,
    storage_class,
)

__all__ = [
    "CONTROLLERS",
    "Target",
    "download",
    "main",
    "render",
    "selection",
    "storage_class",
]

if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Keep legacy and relocated imports on the same module state.
    sys.modules[__name__] = _implementation
