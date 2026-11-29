"""Compatibility entry point for the harness Markdown link check."""

import sys
from pathlib import Path

if __name__ == "__main__" and not __package__:
    # Direct path invocation only adds scripts/ to Python's import path.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness.check_docs import (
    EXTERNAL_SCHEMES,
    HEADING,
    IGNORED_DIRECTORIES,
    LINK,
    REFERENCE,
    heading_anchors,
    main,
    markdown_files,
    validate_links,
    visible_lines,
)

__all__ = [
    "EXTERNAL_SCHEMES",
    "HEADING",
    "IGNORED_DIRECTORIES",
    "LINK",
    "REFERENCE",
    "heading_anchors",
    "main",
    "markdown_files",
    "validate_links",
    "visible_lines",
]

if __name__ == "__main__":
    raise SystemExit(main())
