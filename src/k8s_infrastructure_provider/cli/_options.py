"""Value options for the installed command only."""

import argparse
from typing import Any


class Once(argparse.Action):
    """Reject empty and repeated selections before converting paths or dispatching."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        if not values or getattr(namespace, self.dest) is not None:
            parser.error(f"Supply {option_string} only once with a non-empty value.")
        setattr(namespace, self.dest, values)
