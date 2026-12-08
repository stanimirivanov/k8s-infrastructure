"""Run and reap only the original provider commands owned by the cycle."""

from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from .....local_kind import ROOT
from .....runtime import diagnostics as failure
from .....runtime.processes import checked_output, terminate
from .. import preparation

OUTPUT_BYTES = 64 * 1024
SOURCE_BYTES = 16 * 1024**2
SOURCE_ENTRIES = 1024
STOP_SECONDS = 15
CHILD = Path(__file__).with_name("_cycle_child.py")


def native_command(artifact: str, module: str, guard: dict, args: list[str]) -> list[str]:
    """Use isolated Python and the locked dependencies already in scope."""
    return [
        sys.executable,
        "-I",
        "-S",
        "-B",
        "-c",
        "import runpy, sys; raise SystemExit(runpy.run_path(sys.argv.pop(1))['main']())",
        str(CHILD),
        sysconfig.get_path("purelib"),
        sysconfig.get_path("platlib"),
        module,
        artifact,
        json.dumps(guard, separators=(",", ":")),
        *args,
    ]


@contextmanager
def reviewed_source(checkout: Path, selection: dict, attempt: Path) -> Iterator[Path]:
    """Materialize the exact Git tree without running from the user's tree."""
    revision = selection["providerRevision"]
    tree = preparation.git_output(
        checkout, ["ls-tree", "-r", "-t", "-l", "-z", revision], limit=1024**2
    )
    entries = tree.rstrip(b"\0").split(b"\0")
    total = 0
    for entry in entries:
        metadata, _, _name = entry.partition(b"\t")
        mode, _, _oid, size = metadata.split()
        if mode in {b"100644", b"100755"}:
            total += int(size)
        elif mode != b"040000":
            raise ValueError("Reviewed provider tree requires ordinary files and directories")
    if len(entries) > SOURCE_ENTRIES or total > SOURCE_BYTES:
        raise ValueError("Reviewed provider tree exceeds its size bound")
    archive = preparation.git_output(
        checkout, ["archive", "--format=tar", revision], limit=SOURCE_BYTES
    )
    objects = preparation.git_output(
        checkout, ["rev-parse", "--path-format=absolute", "--git-path", "objects"], limit=4096
    ).removesuffix(b"\n")
    if not os.path.isabs(objects) or b"\n" in objects:
        raise ValueError("Expected an ordinary Git object directory path")

    with tempfile.TemporaryDirectory(prefix="cycle-provider-", dir=attempt) as directory:
        source = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tracked:
            members = tracked.getmembers()
            if len(members) > SOURCE_ENTRIES or any(
                not (member.isfile() or member.isdir()) or ".git" in member.name.lower().split("/")
                for member in members
            ):
                raise ValueError("Invalid reviewed provider archive")
            tracked.extractall(source, members=members, filter="data")
        preparation.git_output(source, ["init", "--quiet", "--template=", "--object-format=sha1"])
        # A detached HEAD and index prove the native Git provenance. The
        # immutable committed objects stay in the original local object store.
        (source / ".git/objects/info/alternates").write_bytes(objects + b"\n")
        (source / ".git/HEAD").write_text(revision + "\n", encoding="ascii")
        preparation.git_output(source, ["read-tree", revision])
        preparation.reviewed_checkout(source, selection)
        if (source / "uv.lock").read_bytes() != (ROOT / "uv.lock").read_bytes():
            raise failure.IdentityMismatch("Provider and coordinator dependency locks differ")
        checked_output(
            native_command(selection["artifactDigest"], "minimal_bootstrap", {}, []),
            source,
            env={"PATH": os.environ.get("PATH", os.defpath)},
            timeout=15,
            limit=4096,
        )
        yield source


class Child:
    """Read bounded stdout without blocking the collector supervisor."""

    def __init__(self, process: subprocess.Popen[bytes], timeout: int) -> None:
        self.process = process
        self.deadline = time.monotonic() + timeout
        self.output = bytearray()
        assert process.stdout is not None
        self.fd = process.stdout.fileno()
        os.set_blocking(self.fd, False)

    def poll(self) -> tuple[int, dict] | None:
        """Read the child's final result or enforce its independent deadline."""
        code = self.process.poll()
        eof = False
        while time.monotonic() < self.deadline:
            try:
                chunk = os.read(self.fd, min(4096, OUTPUT_BYTES + 1 - len(self.output)))
            except BlockingIOError:
                break
            if not chunk:
                eof = True
                break
            self.output.extend(chunk)
            if len(self.output) > OUTPUT_BYTES:
                raise ValueError("Native result exceeds the output bound")
        if code is None or not eof:
            if time.monotonic() >= self.deadline:
                raise TimeoutError("Native operation deadline exhausted")
            return None
        try:
            result = json.loads(self.output)
        except (UnicodeDecodeError, json.JSONDecodeError):
            result = {}
        return code, result if isinstance(result, dict) else {}


@contextmanager
def launch(
    source: Path,
    artifact: str,
    module: str,
    args: list[str],
    timeout: int,
    *,
    guard: dict | None = None,
) -> Iterator[Child]:
    """Use a private process group with bounded native cancellation and reap."""
    excluded = ("GIT_", "PYTHON")
    env = {key: value for key, value in os.environ.items() if not key.startswith(excluded)}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_NO_OPTIONAL_LOCKS="1")
    with subprocess.Popen(
        native_command(artifact, module, guard or {}, args),
        cwd=source,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        try:
            yield Child(process, timeout)
        finally:
            if process.poll() is None:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=STOP_SECONDS)
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    terminate(process)


def check_result(result: tuple[int, dict], phase: str, *, accepted: tuple[int, ...] = (0,)) -> dict:
    """Preserve safe native failure categories and hold back child output."""
    code, report = result
    if code not in accepted:
        diagnostic = report.get("failure")
        category = diagnostic.get("category") if isinstance(diagnostic, dict) else None
        if category not in {"timeout", "cancelled", "identity-mismatch"}:
            category = "native-operation-failed"
        raise failure.Failure({"category": category, "phase": phase, "exitCode": code})
    return report
