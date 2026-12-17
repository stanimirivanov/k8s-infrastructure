"""Bind checkout commands and package data to the reviewed Git tree."""

import hashlib
import io
import os
import tarfile
from collections.abc import Iterator
from pathlib import Path


def source_paths(root: Path) -> Iterator[Path]:
    """Yield checkout-relative Python and package inputs, including local additions."""
    for directory in ("scripts", "src"):
        base = root / directory
        if base.is_symlink():
            raise ValueError(f"Linked provider source refused: {directory}")
        for path in base.rglob("*"):
            name = path.relative_to(root)
            if path.is_symlink():
                raise ValueError(f"Linked provider source refused: {name}")
            if path.is_file() and _included(name):
                yield name


def _included(name: Path) -> bool:
    if "__pycache__" in name.parts:
        return False
    if name.parts[0] == "scripts":
        return name.suffix == ".py"
    return not name.parts[1].endswith(".egg-info")


def _matches_blob(path: Path, oid: bytes) -> bool:
    # Git object IDs include the blob header. The selected tree sets the algorithm.
    data = path.read_bytes()
    digest = hashlib.new("sha256" if len(oid) == 64 else "sha1", usedforsecurity=False)
    digest.update(f"blob {len(data)}\0".encode())
    digest.update(data)
    return digest.hexdigest().encode() == oid


def archive_errors(root: Path, tree: bytes) -> list[str]:
    """Compare extracted files with NUL-delimited recursive git ls-tree output."""
    errors = []
    expected = set()
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        metadata, raw_path = entry.split(b"\t", 1)
        mode, kind, oid = metadata.split()
        name = os.fsdecode(raw_path)
        expected.add(Path(name))
        path = root / name
        if mode not in {b"100644", b"100755"} or kind != b"blob" or path.is_symlink():
            errors.append(f"{name}: expected a regular Git file")
        elif not path.is_file():
            label = "Python source" if name.endswith(".py") else "provider data"
            errors.append(f"{name}: committed {label} missing from archive")
        elif not _matches_blob(path, oid):
            errors.append(f"{name}: archive differs from reviewed Git blob")
    if not errors:
        errors.extend(
            f"{name}: unexpected provider source"
            for name in sorted(set(source_paths(root)) - expected)
        )
    return errors


def extract_reviewed_archive(archive: bytes, root: Path, tree: bytes) -> None:
    """Extract into private scratch and check the Git inputs before executing the pin."""
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tracked:
        if any(not (entry.isfile() or entry.isdir()) for entry in tracked):
            raise ValueError("Reviewed provider archive requires regular files")
        tracked.extractall(root, filter="data")  # noqa: S202
    errors = archive_errors(root, tree)
    if errors:
        raise ValueError(errors[0])
