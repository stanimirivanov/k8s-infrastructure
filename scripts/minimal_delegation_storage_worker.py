"""Preserve the original delegation storage worker imports."""

import sys
from pathlib import Path

if __package__:
    from .providers.local_kind.minimal_demo.delegation import storage_worker as _implementation
    from .providers.local_kind.minimal_demo.delegation.storage_worker import (
        NO_LINK,
        contend,
        exercise,
        main,
        open_regular,
        regular,
        write_private,
    )
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.providers.local_kind.minimal_demo.delegation import (
        storage_worker as _implementation,
    )

__all__ = [
    "NO_LINK",
    "contend",
    "exercise",
    "main",
    "open_regular",
    "regular",
    "write_private",
]

if __name__ == "__main__":
    raise SystemExit(_implementation.main())

# Share module state with the grouped implementation.
sys.modules[__name__] = _implementation
