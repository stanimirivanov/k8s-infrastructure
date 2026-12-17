"""Run the original network and database protocols from a reviewed checkout."""

from __future__ import annotations

import json
import os
import subprocess  # noqa: S404  Only fixed checkout worker modules run here.
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, BinaryIO, TypedDict, cast

from ._manifests import Asset, DatabaseRelease, Manifest, database_assets, network_assets
from ._transport import AssetWorkerError, DownloadError, Failure, worker_report

_RELEASE_MAX_BYTES = 64 * 1024


class NetworkRelease(TypedDict):
    """Describe the reviewed inputs needed by the network worker."""

    cilium: Asset
    gateway: Asset
    ciliumCRDs: list[Asset]


type StopWorker = Callable[[subprocess.Popen[bytes]], None]


def _worker_command(root: Path, name: str, *args: str) -> list[str]:
    required = ("scripts/__init__.py", f"scripts/{name}.py", "src/__init__.py")
    if not all((root / path).is_file() for path in required):
        raise FileNotFoundError(
            f"scripts.{name} requires its original launcher in a reviewed checkout"
        )
    return [sys.executable, "-m", f"scripts.{name}", *args]


def run_asset_worker(
    command: list[str],
    data: bytes,
    *,
    root: Path,
    timeout: int,
    terminate: StopWorker,
) -> bytes:
    """Keep the caller's deadline over parsing and terminate all owned transfers."""
    with subprocess.Popen(  # noqa: S603
        command,
        cwd=root,
        env={**os.environ, "K8S_ASSET_REPORT": "v1"},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(data, timeout=timeout)
        except BaseException as error:
            terminate(process)
            if isinstance(error, subprocess.TimeoutExpired):
                raise error from DownloadError(Failure.TIMEOUT)
            raise
        if process.returncode:
            failure = AssetWorkerError(process.returncode, command, stdout, stderr)
            if failure.failure is Failure.TIMEOUT:
                raise TimeoutError(Failure.TIMEOUT.value) from DownloadError(Failure.TIMEOUT)
            raise failure
    return stdout


def worker_entry(action: Callable[[], None]) -> None:
    """Report a sanitized download failure with the worker's existing exit status."""
    try:
        action()
    except DownloadError as error:
        if os.environ.get("K8S_ASSET_REPORT") == "v1":
            sys.stderr.buffer.write(worker_report(error.failure))
            sys.exit(1)
        sys.exit(str(error))


def _checked_release(source: bytes | BinaryIO) -> bytes:
    data = source if isinstance(source, bytes) else source.read(_RELEASE_MAX_BYTES + 1)
    if len(data) > _RELEASE_MAX_BYTES:
        raise DownloadError(Failure.RELEASE_SIZE)
    return data


def read_release_declaration(source: Path | bytes) -> bytes:
    """Return bounded database or network declaration bytes unchanged for selection."""
    if isinstance(source, bytes):
        return _checked_release(source)
    with source.open("rb") as stream:
        return _checked_release(stream)


def network_worker_output(
    data: bytes, *, root: Path, timeout: int, terminate: StopWorker
) -> tuple[bytes, list[Manifest]]:
    """Put a wall-clock bound on the worker, including blocking HTTP reads."""
    _checked_release(data)
    with tempfile.TemporaryDirectory(prefix="network-download-") as directory:
        path = Path(directory)
        run_asset_worker(
            _worker_command(root, "network_assets", directory),
            data,
            root=root,
            timeout=timeout,
            terminate=terminate,
        )
        return (path / "chart.tgz").read_bytes(), cast(
            list[Manifest], json.loads((path / "crds.json").read_bytes())
        )


def database_worker_output(
    data: bytes, *, root: Path, timeout: int, terminate: StopWorker
) -> dict[str, list[Manifest]]:
    """Read the legacy database worker's JSON within the caller's deadline."""
    _checked_release(data)
    stdout = run_asset_worker(
        _worker_command(root, "database_assets"),
        data,
        root=root,
        timeout=timeout,
        terminate=terminate,
    )
    return cast(dict[str, list[Manifest]], json.loads(stdout))


def _select_worker_release(select: Callable[[bytes], Mapping[str, Any]]) -> Mapping[str, Any]:
    data = _checked_release(sys.stdin.buffer)
    try:
        return select(data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise DownloadError(Failure.RELEASE_JSON) from None


def write_network_worker(path: Path, select: Callable[[bytes], Mapping[str, Any]]) -> None:
    """Write the legacy network worker output in parent-owned scratch space."""
    release = cast(NetworkRelease, _select_worker_release(select))
    chart, crds = network_assets(release["cilium"], release["gateway"], release["ciliumCRDs"])
    (path / "chart.tgz").write_bytes(chart)
    (path / "crds.json").write_text(json.dumps(crds), encoding="utf-8")


def write_database_worker(select: Callable[[bytes], Mapping[str, Any]]) -> None:
    """Write the legacy database worker's JSON to stdout."""
    release = cast(DatabaseRelease, _select_worker_release(select))
    assets = database_assets(release["assets"], release["images"], quiet=True)
    sys.stdout.write(json.dumps(assets) + "\n")
