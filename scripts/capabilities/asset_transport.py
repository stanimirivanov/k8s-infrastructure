"""Resolve the asset transport from the same checkout as the legacy workers."""

from __future__ import annotations

import subprocess
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

from ..runtime.processes import terminate

_ROOT = Path(__file__).resolve().parents[2]
SOURCE_PATH = Path("src/k8s_infrastructure_provider/asset_transport.py")


def _load_reviewed_transport() -> ModuleType:
    path = _ROOT / SOURCE_PATH
    spec = spec_from_file_location("_reviewed_asset_transport", path)
    if spec is None or spec.loader is None:
        raise ImportError("Cannot load the reviewed asset transport")
    transport = module_from_spec(spec)
    spec.loader.exec_module(transport)
    return transport


_implementation = _load_reviewed_transport()
DownloadError = _implementation.DownloadError
Failure = _implementation.Failure
fetch_assets = _implementation.fetch_assets

__all__ = ["DownloadError", "SOURCE_PATH", "fetch_assets", "run_asset_worker"]


class AssetWorkerError(subprocess.CalledProcessError):
    """Preserve worker command failure details and expose a safe diagnosis."""

    def __str__(self) -> str:
        if self.stderr in {f"{failure.value}\n".encode() for failure in Failure}:
            return self.stderr.decode().strip()
        return super().__str__()


def run_asset_worker(command: list[str], data: bytes, *, timeout: int) -> bytes:
    """Keep the caller's deadline over parsing and terminate all owned transfers."""
    with subprocess.Popen(
        command,
        cwd=_ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(data, timeout=timeout)
        except BaseException:
            terminate(process)
            raise
        if stderr == f"{Failure.TIMEOUT.value}\n".encode() and process.returncode:
            raise TimeoutError(Failure.TIMEOUT.value)
        if process.returncode:
            raise AssetWorkerError(process.returncode, command, stdout, stderr)
    return stdout
