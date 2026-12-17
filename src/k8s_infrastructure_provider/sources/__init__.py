"""Verify the caller's selected source tree before running checkout commands."""

from ._archive import archive_errors, extract_reviewed_archive, source_paths

__all__ = ["archive_errors", "extract_reviewed_archive", "source_paths"]
