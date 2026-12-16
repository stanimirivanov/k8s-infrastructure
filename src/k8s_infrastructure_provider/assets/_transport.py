"""Fetch reviewed HTTPS assets within explicit byte and time limits."""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess  # noqa: S404  This module runs only its own Python worker.
import sys
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from enum import Enum
from functools import partial
from http.client import HTTPException, HTTPResponse
from pathlib import Path
from typing import cast
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPErrorProcessor, Request, build_opener

SOURCE_PATHS = (
    Path("src/__init__.py"),
    Path("src/k8s_infrastructure_provider/__init__.py"),
    Path("src/k8s_infrastructure_provider/_readiness.py"),
    Path("src/k8s_infrastructure_provider/assets/__init__.py"),
    Path("src/k8s_infrastructure_provider/assets/_argo.py"),
    Path("src/k8s_infrastructure_provider/assets/_kustomize.py"),
    Path("src/k8s_infrastructure_provider/assets/argo/base/kustomization.yaml"),
    Path("src/k8s_infrastructure_provider/assets/argo/minimal.yaml"),
    Path("src/k8s_infrastructure_provider/assets/_database.py"),
    Path("src/k8s_infrastructure_provider/assets/database/base/kustomization.yaml"),
    Path("src/k8s_infrastructure_provider/assets/database/minimal.yaml"),
    Path("src/k8s_infrastructure_provider/assets/database/checkout.yaml"),
    Path("src/k8s_infrastructure_provider/assets/_manifests.py"),
    Path("src/k8s_infrastructure_provider/assets/_publisher.py"),
    Path("src/k8s_infrastructure_provider/assets/cnpg-1.30.1.sig"),
    Path("src/k8s_infrastructure_provider/assets/kind-storage.yaml"),
    Path("src/k8s_infrastructure_provider/assets/_transport.py"),
    Path("src/k8s_infrastructure_provider/assets/_workflows.py"),
)

_WORKER = Path(__file__).resolve()
_ORIGINS = {"github.com", "raw.githubusercontent.com", "helm.cilium.io"}
_RELEASE_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
_REDIRECT_CODES = {301, 302, 303, 307, 308}
_READ_SIZE = 64 * 1024
_WORKERS = 4


class Failure(Enum):
    """Fixed diagnostics safe to report across worker boundaries."""

    URL = "Upstream asset URL refused"
    REDIRECT = "Upstream asset redirect refused"
    NETWORK = "Upstream asset network failure"
    TIMEOUT = "Upstream asset download timed out"
    SIZE = "Upstream asset exceeds its size limit"
    DIGEST = "Upstream asset SHA-256 mismatch"
    WORKER = "Upstream asset worker failed"
    SIGNATURE = "Upstream publisher signature missing or invalid"
    VERIFIER = "Publisher verification requires the locked cryptography dependency (tls extra)"
    PIN = "Unexpected networking pin fields"
    DATABASE_DOCUMENT = "Invalid database resource documents"
    RELEASE_SIZE = "Asset release declaration exceeds its byte limit"
    RELEASE_JSON = "Invalid asset release JSON"


class DownloadError(ValueError):
    """Expose the failure category without response data or signed URLs."""

    def __init__(self, failure: Failure) -> None:
        """Record a reason that is safe to show to operators."""
        super().__init__(failure.value)
        self.failure = failure


class _RawResponses(HTTPErrorProcessor):
    # Inspect the redirect before urllib can follow it or drain its body.
    def http_response(self, request: Request, response: HTTPResponse) -> HTTPResponse:
        return response

    https_response = http_response


def _open(url: str, *, timeout: float) -> HTTPResponse:
    return cast(HTTPResponse, build_opener(_RawResponses()).open(url, timeout=timeout))


def _approved(url: str, hosts: set[str], *, allow_query: bool = False) -> bool:
    if not url.isascii() or any(ord(char) <= 32 or ord(char) == 127 for char in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.netloc in hosts
        and parts.path.startswith("/")
        and "#" not in url
        and (allow_query or "?" not in url)
    )


def _read(response: HTTPResponse, digest: str, limit: int) -> bytes:
    if response.status != 200:
        raise DownloadError(Failure.NETWORK)
    length = response.getheader("Content-Length")
    expected = int(length) if length is not None and length.isdecimal() else None
    if expected is not None and expected > limit:
        raise DownloadError(Failure.SIZE)
    data = bytearray()
    sha256 = hashlib.sha256()
    while chunk := response.read(min(_READ_SIZE, limit + 1 - len(data))):
        data.extend(chunk)
        if len(data) > limit:
            raise DownloadError(Failure.SIZE)
        sha256.update(chunk)
    if expected is not None and len(data) != expected:
        raise DownloadError(Failure.NETWORK)
    if sha256.hexdigest() != digest:
        raise DownloadError(Failure.DIGEST)
    return bytes(data)


def transfer(url: str, digest: str, limit: int) -> bytes:
    """Verify one stream inside a subprocess supervised by fetch_assets."""
    if limit <= 0:
        raise DownloadError(Failure.SIZE)
    if not _approved(url, _ORIGINS):
        raise DownloadError(Failure.URL)
    try:
        with _open(url, timeout=30) as response:
            if response.status not in _REDIRECT_CODES:
                return _read(response, digest, limit)
            destination = response.getheader("Location", "")
        if urlsplit(url).netloc != "github.com" or not _approved(
            destination, _RELEASE_HOSTS, allow_query=True
        ):
            raise DownloadError(Failure.REDIRECT)
        with _open(destination, timeout=30) as response:
            if response.status in _REDIRECT_CODES:
                raise DownloadError(Failure.REDIRECT)
            return _read(response, digest, limit)
    except URLError as error:
        failure = Failure.TIMEOUT if isinstance(error.reason, TimeoutError) else Failure.NETWORK
        raise DownloadError(failure) from None
    except TimeoutError:
        raise DownloadError(Failure.TIMEOUT) from None
    except DownloadError:
        raise
    except (OSError, HTTPException, ValueError):
        raise DownloadError(Failure.NETWORK) from None


def _fetch(
    asset: tuple[str, str], *, limit: int, deadline: float, transfer_timeout: float
) -> bytes:
    remaining = min(transfer_timeout, deadline - time.monotonic())
    if remaining <= 0:
        raise DownloadError(Failure.TIMEOUT)
    url, digest = asset
    try:
        # Only the current interpreter and this module form the command.
        # Release URLs and other input are sent over stdin.
        process = subprocess.run(  # noqa: S603
            [sys.executable, str(_WORKER)],
            input=json.dumps([url, digest, limit]).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=remaining,
        )
    except subprocess.TimeoutExpired:
        raise DownloadError(Failure.TIMEOUT) from None
    except OSError:
        raise DownloadError(Failure.WORKER) from None
    if process.returncode:
        index = process.returncode - 10
        failures = list(Failure)
        raise DownloadError(failures[index] if 0 <= index < len(failures) else Failure.WORKER)
    # Python startup hooks can write to the same pipe as the asset.
    # Check the bytes the parser will receive, even after worker success.
    if len(process.stdout) > limit:
        raise DownloadError(Failure.SIZE)
    if hashlib.sha256(process.stdout).hexdigest() != digest:
        raise DownloadError(Failure.DIGEST)
    return process.stdout


def fetch_assets(
    assets: Iterable[tuple[str, str]],
    *,
    limit: int,
    operation_timeout: float = 180,
    transfer_timeout: float = 60,
) -> list[bytes]:
    """Return verified bytes in request order with at most four active transfers."""
    if limit <= 0:
        raise DownloadError(Failure.SIZE)
    if not all(math.isfinite(t) and t > 0 for t in (operation_timeout, transfer_timeout)):
        raise DownloadError(Failure.TIMEOUT)
    deadline = time.monotonic() + operation_timeout
    requests = list(assets)
    for url, digest in requests:
        if not _approved(url, _ORIGINS):
            raise DownloadError(Failure.URL)
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise DownloadError(Failure.DIGEST)
    fetch = partial(_fetch, limit=limit, deadline=deadline, transfer_timeout=transfer_timeout)
    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        return list(pool.map(fetch, requests))


class AssetWorkerError(subprocess.CalledProcessError):
    """Preserve worker command failure details and expose a safe diagnosis."""

    @property
    def failure(self) -> Failure | None:
        """Recognize only a complete diagnostic emitted by the transfer worker."""
        return next((f for f in Failure if self.stderr == f"{f.value}\n".encode()), None)

    def __str__(self) -> str:
        """Report known transport errors without exposing worker output."""
        reason = self.failure
        return reason.value if reason else super().__str__()


def failure_evidence(error: DownloadError | AssetWorkerError, phase: str) -> dict[str, object]:
    """Retain a fixed reason without serializing worker output or URLs."""
    fields: dict[str, object] = {"category": "dependency-failure", "phase": phase}
    if isinstance(error, AssetWorkerError):
        fields["exitCode"] = error.returncode
    reason = error.failure
    if reason is not None:
        fields["assetFailure"] = reason.name.lower()
    if reason is Failure.TIMEOUT:
        fields.update(category="timeout", timedOut=True)
    return fields


type StopWorker = Callable[[subprocess.Popen[bytes]], None]


def run_asset_worker(
    command: list[str],
    data: bytes,
    *,
    root: Path,
    timeout: int,
    terminate: StopWorker,
) -> bytes:
    """Keep the caller's deadline over parsing and terminate all owned transfers."""
    # Legacy dispatch supplies a fixed Python worker command.
    with subprocess.Popen(  # noqa: S603
        command,
        cwd=root,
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


def worker_entry(action: Callable[[], None]) -> None:
    """Report a sanitized download failure with the worker's existing exit status."""
    try:
        action()
    except DownloadError as error:
        sys.exit(str(error))


def _main() -> int:
    url, digest, limit = json.load(sys.stdin)
    try:
        sys.stdout.buffer.write(transfer(url, digest, limit))
    except DownloadError as error:
        return 10 + list(Failure).index(error.failure)
    return 0


if __name__ == "__main__":
    sys.exit(_main())
