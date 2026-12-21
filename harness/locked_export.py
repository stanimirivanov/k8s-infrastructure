"""Compare uv's full requirements export with the reviewed registry artifacts."""

import re
import sys
import tomllib
from collections import Counter
from pathlib import Path

from pip_requirements_parser import PipError, RequirementsFile

type Release = tuple[str, str, tuple[str, ...]]


def _locked(lock: Path) -> Counter[Release]:
    with lock.open("rb") as stream:
        packages = tomllib.load(stream)["package"]
    expected: Counter[Release] = Counter()
    for package in packages:
        if package["source"] == {"editable": "."}:
            continue
        artifacts = list(package.get("wheels", []))
        if "sdist" in package:
            artifacts.append(package["sdist"])
        hashes = tuple(sorted(item["hash"] for item in artifacts))
        if not hashes or not all(re.fullmatch(r"sha256:[0-9a-f]{64}", value) for value in hashes):
            raise ValueError("missing locked artifact")
        expected[package["name"], "==" + package["version"], hashes] += 1
    return expected


def check_export(lock: Path, source: Path = Path("/dev/stdin")) -> int:
    """Check every exported hash, including inactive platform pins.

    Return one on invalid or incomplete input and zero on an exact match.
    The caller checks lock freshness and the export process status first.
    """
    try:
        exported = RequirementsFile.from_file(str(source))
        if exported.invalid_lines or exported.options or not exported.requirements:
            raise ValueError("invalid export")
        actual: Counter[Release] = Counter()
        active: dict[str, str] = {}
        for pin in exported.requirements:
            if not pin.hash_options:
                print("Exported requirement does not contain a hash", file=sys.stderr)
                return 1
            if not pin.name or pin.is_url or pin.is_editable:
                raise ValueError("expected a registry release")
            version = str(pin.specifier)
            actual[pin.name, version, tuple(sorted(pin.hash_options))] += 1
            if pin.match_marker() and active.setdefault(pin.name, version) != version:
                raise ValueError("conflicting active versions")
        if actual != _locked(lock):
            raise ValueError("release or hash mismatch")
    except (OSError, KeyError, TypeError, ValueError, PipError):
        print("Invalid export or release hashes differ from uv.lock", file=sys.stderr)
        return 1
    print("Locked export hash preflight passed")
    return 0
