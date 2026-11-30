"""Run provider configuration verification through its original command."""

import sys

from .verification import configuration as _implementation
from .verification.configuration import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Keep both import paths on the same module state.
    sys.modules[__name__] = _implementation
