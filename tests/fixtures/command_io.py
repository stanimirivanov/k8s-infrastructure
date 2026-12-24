"""Fill both output pipes before slowly reading private input to EOF."""

import os
import sys
import time
from pathlib import Path


def exchange():
    for _ in range(32):
        os.write(1, b"x" * 4096)
        os.write(2, b"private-" * 512)
    os.write(1, bytes([195]))
    for _ in range(64):
        time.sleep(0.002)
        if sys.stdin.buffer.read(4096) != b"private-" * 512:
            sys.exit(2)
    if sys.stdin.buffer.read(1):
        sys.exit(3)
    os.write(1, bytes([169]))


def retain(mode: str, marker: Path):
    if mode == "orphan" and os.fork():
        sys.exit(0)
    if mode == "closed":
        os.close(1)
        os.close(2)
    marker.write_text(str(os.getpid()))
    if mode == "busy":
        for _ in range(5000):
            os.write(1, b"x" * 1024)
            os.write(2, b"private-")
            time.sleep(0.001)
    time.sleep(8)


def child(*args: str) -> list[str]:
    """Import only this fixture directory in an isolated interpreter."""
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from command_io import exchange, retain, Path; "
        "retain(sys.argv[2], Path(sys.argv[3])) if len(sys.argv)>2 else exchange()"
    )
    return [sys.executable, "-I", "-c", code, str(Path(__file__).parent), *args]
