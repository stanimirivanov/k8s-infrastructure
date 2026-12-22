"""Private, immutable, content-addressed release files for offline readers."""

import re
from dataclasses import dataclass
from pathlib import Path

from ._codec import digest
from ._private import private, read_private


@dataclass(frozen=True)
class ReleaseStore:
    """Read the exact bytes at a reviewed digest without a network fallback."""

    directory: Path
    network_limit = 32 * 1024 * 1024
    manifest_limit = 16 * 1024 * 1024

    @classmethod
    def selected(cls, root: Path) -> "ReleaseStore | None":
        """An absent opt-in directory preserves the existing online path."""
        directory = root / "release-inputs"
        try:
            directory.lstat()
        except FileNotFoundError:
            return None
        private(directory, directory=True)
        return cls(directory / "sha256")

    def read(self, sha256: str, limit: int) -> bytes:
        """Check custody, bounds and integrity on each read, including warm hits."""
        if not re.fullmatch(r"[a-f0-9]{64}", sha256):
            raise ValueError("Invalid release digest")
        try:
            data = read_private(self.directory / sha256, limit)
        except (OSError, ValueError, RuntimeError):
            raise ValueError(
                "Incomplete or unsafe staged inputs. Inspect the release cache."
            ) from None
        if digest(data) != sha256:
            raise ValueError("Staged release SHA-256 mismatch. Inspect the release cache.")
        return data
