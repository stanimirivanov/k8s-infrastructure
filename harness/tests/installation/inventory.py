"""Match the installation replays to the reviewed harness registry."""

import tomllib
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[2]
FIXTURES = HARNESS / "tests/fixtures/installation"


def reviewed_programs(directory: Path = FIXTURES / "replays") -> list[Path]:
    with (HARNESS / "manifest.toml").open("rb") as stream:
        modules = tomllib.load(stream)["inventory"]["python"]
    names = {Path(path).name for path, kind in modules.items() if kind == "installation-replay"}
    files = {path.name for path in directory.glob("*.py") if path.name != "__init__.py"}
    if not names or names != files:
        raise AssertionError(f"Replay inventory mismatch: {sorted(names ^ files)}")
    programs = [directory / name for name in sorted(names)]
    for program in programs:
        if not program.read_text().strip():
            raise AssertionError(f"Empty capability replay: {program.name}")
    return programs
