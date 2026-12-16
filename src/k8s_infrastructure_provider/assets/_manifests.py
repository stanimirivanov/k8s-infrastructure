"""Parse verified capability assets and handle legacy worker exchanges."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from importlib.resources import files
from pathlib import Path
from typing import Any, BinaryIO, TypedDict, cast

import yaml

from ._publisher import verify_publisher_pin
from ._transport import DownloadError, Failure, StopWorker, fetch_assets, run_asset_worker

MANIFEST_MAX_BYTES = 16 * 1024 * 1024
NETWORK_MAX_BYTES = 32 * 1024 * 1024
_RELEASE_MAX_BYTES = 64 * 1024
_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

type Asset = Mapping[str, str]
type Manifest = dict[str, Any]


class NetworkRelease(TypedDict):
    """Describe the reviewed inputs needed by the network worker."""

    cilium: Asset
    gateway: Asset
    ciliumCRDs: list[Asset]


class DatabaseRelease(TypedDict):
    """Describe the reviewed inputs needed by the database worker."""

    assets: dict[str, Asset]
    images: dict[str, str]


def _sources(assets: Iterable[Asset]) -> Iterable[tuple[str, str]]:
    return ((asset["url"], asset["sha256"]) for asset in assets)


def _load_documents(data: bytes | str) -> list[Manifest]:
    # The pinned CRDs are large, so use the native safe loader when available.
    return list(yaml.load_all(data, Loader=_SAFE_LOADER))


def _verify_manifest(
    data: bytes, asset: Asset, capability: str, limit: int = MANIFEST_MAX_BYTES
) -> None:
    if len(data) > limit or hashlib.sha256(data).hexdigest() != asset["sha256"]:
        raise ValueError(f"{capability} asset size or SHA-256 mismatch")


def verify_network_asset(data: bytes, asset: Asset) -> bytes:
    """Check staged chart bytes before passing them to Helm."""
    _verify_manifest(data, asset, "Networking", NETWORK_MAX_BYTES)
    verify_publisher_pin(asset)
    return data


def _publishers(pins: Sequence[Asset], *, quiet: bool = False) -> None:
    # fetch_assets already checked the SHA-256 of every returned byte stream.
    verified = [name for asset in pins if (name := verify_publisher_pin(asset))]
    if not quiet:
        sys.stdout.write(
            f"SHA-256 verified: {len(pins)} assets. Publisher signatures verified: "
            f"{', '.join(verified) or 'none'}. {len(pins) - len(verified)} digest-only.\n"
        )


def _database_documents(data: bytes) -> list[Manifest]:
    """Admit complete, named resource documents in their original order."""
    try:
        documents = _load_documents(data)
    except (yaml.YAMLError, ValueError, OverflowError, TypeError):
        # Loader diagnostics can contain the source line and its values.
        raise DownloadError(Failure.DATABASE_DOCUMENT) from None
    if not documents:
        raise DownloadError(Failure.DATABASE_DOCUMENT)
    for document in documents:
        match document:
            case {
                "apiVersion": str(version),
                "kind": str(kind),
                "metadata": {"name": str(name)},
            } if version.strip() and kind.strip() and name.strip():
                continue
            case _:
                raise DownloadError(Failure.DATABASE_DOCUMENT)
    return documents


def parse_database_asset(data: bytes, asset: Mapping[str, str]) -> list[Manifest]:
    """Verify staged database bytes before parsing the YAML documents."""
    _verify_manifest(data, asset, "Database")
    verify_publisher_pin(asset)
    return _database_documents(data)


def _delegated_documents(data: bytes) -> list[Manifest]:
    documents = _load_documents(data)
    if not documents or not all(isinstance(item, dict) for item in documents):
        raise ValueError("Invalid delegated Argo resource documents")
    return documents


def parse_delegated_asset(data: bytes, asset: Mapping[str, str]) -> list[Manifest]:
    """Verify staged Argo bytes before parsing the resource documents."""
    _verify_manifest(data, asset, "Delegated Argo")
    return _delegated_documents(data)


def delegated_argo_assets(assets: Mapping[str, Asset]) -> dict[str, list[Manifest]]:
    """Stage and parse the delegated Argo release inventory."""
    for name in assets:
        sys.stdout.write(f"Verifying pinned {name} manifest...\n")
    sys.stdout.flush()
    data = fetch_assets(_sources(assets.values()), limit=MANIFEST_MAX_BYTES)
    return {name: _delegated_documents(item) for name, item in zip(assets, data, strict=True)}


def database_assets(
    assets: Mapping[str, Asset], images: Mapping[str, str], *, quiet: bool = False
) -> dict[str, list[Manifest]]:
    """Stage and parse the database and Kind storage assets."""
    if not quiet:
        sys.stdout.write("Verifying pinned CNPG, Barman, cert-manager and kind storage assets...\n")
        sys.stdout.flush()
    remote = dict(assets)
    documents = {}
    if "kind-storage" in remote:
        documents["kind-storage"] = _kind_storage(remote.pop("kind-storage"), images)
    verified = fetch_assets(_sources(remote.values()), limit=MANIFEST_MAX_BYTES) if remote else []
    _publishers(list(assets.values()), quiet=quiet)
    documents.update(
        (name, _database_documents(data)) for name, data in zip(remote, verified, strict=True)
    )
    return {name: documents[name] for name in assets}


def _kind_storage(source: Asset, images: Mapping[str, str]) -> list[Manifest]:
    # Preserve the upstream selection used for ownership labels. Its URL
    # identifies the reviewed source and is never passed to the transport.
    if source != {
        "version": "0.31.0",
        "url": "https://raw.githubusercontent.com/kubernetes-sigs/kind/v0.31.0/pkg/build/nodeimage/const_storage.go",
        "sha256": "6b6c4ff9b43c288a3c46617aebf2d658991c7dffd6f507c251c003d57d9402c6",
    }:
        raise ValueError("Unreviewed kind storage source or SHA-256")
    with files(__package__).joinpath("kind-storage.yaml").open("rb") as stream:
        data = stream.read(MANIFEST_MAX_BYTES + 1)
    _verify_manifest(
        data,
        {"sha256": "690a2b8349854bf6971c8f9f2b769dce7f1cfd415d855b9abb1f18fd2ffc869b"},
        "Kind storage",
    )
    documents = _database_documents(data)
    (deployment,) = (doc for doc in documents if doc["kind"] == "Deployment")
    (config,) = (doc for doc in documents if doc["kind"] == "ConfigMap")
    (provisioner,) = deployment["spec"]["template"]["spec"]["containers"]
    helper = yaml.safe_load(config["data"]["helperPod.yaml"])
    (container,) = helper["spec"]["containers"]
    command = provisioner["command"]
    if (
        helper["kind"] != "Pod"
        or provisioner["image"] != images["kind-provisioner"].partition("@")[0]
        or container["image"] != images["kind-helper"].partition("@")[0]
        or command[command.index("--helper-image") + 1] != container["image"]
    ):
        raise ValueError("Kind storage images differ from the reviewed manifest")
    return documents


GATEWAY_CRDS = {
    f"{name}.gateway.networking.k8s.io"
    for name in (
        "gatewayclasses",
        "gateways",
        "httproutes",
        "grpcroutes",
        "referencegrants",
        "backendtlspolicies",
        "tlsroutes",
    )
}


def _check_pin_fields(pin: Asset, fields: set[str]) -> None:
    if (
        not isinstance(pin, Mapping)
        or pin.keys() != fields
        or not all(isinstance(value, str) for value in pin.values())
    ):
        raise DownloadError(Failure.PIN)


def validate_network_pins(cilium: Asset, gateway: Asset, cilium_crds: Sequence[Asset]) -> None:
    """Check release declarations offline before preview or staging."""
    if not isinstance(cilium_crds, Sequence) or len(cilium_crds) != 22:
        raise ValueError("Unexpected networking release inventory")
    for item in cilium_crds:
        _check_pin_fields(item, {"url", "sha256"})
    for item in (cilium, gateway):
        _check_pin_fields(item, {"url", "sha256", "version"})
        if not re.fullmatch(r"\d+\.\d+\.\d+", item["version"]):
            raise ValueError("Networking assets require exact release versions")
    if (
        cilium["url"] != f"https://helm.cilium.io/cilium-{cilium['version']}.tgz"
        or gateway["url"]
        != f"https://github.com/kubernetes-sigs/gateway-api/releases/download/v{gateway['version']}/standard-install.yaml"
    ):
        raise ValueError("Networking assets must use official release URLs")
    urls = set()
    for item in [cilium, gateway, *cilium_crds]:
        if not re.fullmatch(r"[a-f0-9]{64}", item["sha256"]) or item["url"] in urls:
            raise ValueError("Missing SHA-256 or duplicate networking asset")
        urls.add(item["url"])
    for item in cilium_crds:
        if not re.fullmatch(
            rf"https://raw\.githubusercontent\.com/cilium/cilium/v{re.escape(cilium['version'])}/pkg/k8s/apis/cilium\.io/client/crds/v2(?:alpha1)?/cilium[a-z0-9]+\.yaml",
            item["url"],
        ):
            raise ValueError("Foreign Cilium CRD source refused")


def network_assets(
    chart: Asset, gateway_api: Asset, cilium_crds: Sequence[Asset]
) -> tuple[bytes, list[Manifest]]:
    """Fetch the reviewed chart and admit the expected Gateway and Cilium CRDs."""
    validate_network_pins(chart, gateway_api, cilium_crds)
    sys.stdout.write("Verifying pinned Cilium chart, 22 Cilium CRDs and Gateway API bundle...\n")
    sys.stdout.flush()
    assets = [chart, gateway_api, *cilium_crds]
    data = fetch_assets(_sources(assets), limit=NETWORK_MAX_BYTES)
    _publishers(assets)
    gateway = _load_documents(data[1])
    selected = [item for item in gateway if item["metadata"]["name"] in GATEWAY_CRDS]
    cilium = []
    for item in data[2:]:
        (document,) = _load_documents(item)
        cilium.append(document)
    if (
        len(selected) != 7
        or len({item["metadata"]["name"] for item in [*selected, *cilium]}) != 29
        or any(item.get("kind") != "CustomResourceDefinition" for item in [*selected, *cilium])
    ):
        raise ValueError("Unexpected Gateway/Cilium API manifest inventory")
    return data[0], [*selected, *cilium]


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
            [sys.executable, "-m", "scripts.network_assets", directory],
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
        [sys.executable, "-m", "scripts.database_assets"],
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
