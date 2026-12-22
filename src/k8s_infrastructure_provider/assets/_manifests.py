"""Verify and decode capability artifacts."""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from importlib.resources import files
from typing import Any, TypedDict

import yaml

from .. import records  # noqa: TID252  Use the private record reader.
from ._publisher import verify_pin
from ._transport import DownloadError, Failure, fetch_assets

MANIFEST_MAX_BYTES = records.ReleaseStore.manifest_limit
NETWORK_MAX_BYTES = records.ReleaseStore.network_limit
_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

type Asset = Mapping[str, str]
type Manifest = dict[str, Any]


class DatabaseRelease(TypedDict):
    """Group reviewed database artifact pins and image references."""

    assets: dict[str, Asset]
    images: dict[str, str]


def _sources(assets: Iterable[Asset]) -> Iterable[tuple[str, str]]:
    return ((asset["url"], asset["sha256"]) for asset in assets)


class _InvalidYaml(DownloadError, yaml.YAMLError):
    """Keep YAML exception handlers working without exposing the source line."""


def _load_documents(
    data: bytes, reason: Failure = Failure.DOCUMENT, *, message: str | None = None
) -> list[Manifest]:
    # Never propagate loader diagnostics containing source lines or values.
    try:
        documents = list(yaml.load_all(data, Loader=_SAFE_LOADER))
    except yaml.YAMLError:
        raise _InvalidYaml(reason, message=message) from None
    except (ValueError, OverflowError, TypeError):
        raise DownloadError(reason, message=message) from None
    if not documents or not all(isinstance(item, dict) for item in documents):
        raise DownloadError(reason, message=message)
    return documents


def _verify_manifest(
    data: bytes, asset: Asset, capability: str, limit: int = MANIFEST_MAX_BYTES
) -> None:
    message = f"{capability} asset size or SHA-256 mismatch"
    if len(data) > limit:
        raise DownloadError(Failure.SIZE, message=message)
    if hashlib.sha256(data).hexdigest() != asset["sha256"]:
        raise DownloadError(Failure.DIGEST, message=message)


def verify_publisher_pin(asset: Asset) -> str | None:
    """Map offline publisher checks to the public asset failure categories."""
    try:
        return verify_pin(asset)
    except ImportError:
        raise DownloadError(Failure.VERIFIER) from None
    except ValueError:
        raise DownloadError(Failure.SIGNATURE) from None


def verify_network_asset(data: bytes, asset: Asset) -> bytes:
    """Check staged chart bytes before passing them to Helm."""
    _verify_manifest(data, asset, "Networking", NETWORK_MAX_BYTES)
    verify_publisher_pin(asset)
    return data


def _publishers(pins: Sequence[Asset], *, quiet: bool = False) -> None:
    # Both sources check the SHA-256 of every returned byte stream.
    verified = [name for asset in pins if (name := verify_publisher_pin(asset))]
    if not quiet:
        sys.stdout.write(
            f"SHA-256 verified: {len(pins)} assets. Publisher signatures verified: "
            f"{', '.join(verified) or 'none'}. {len(pins) - len(verified)} digest-only.\n"
        )


def _database_documents(data: bytes) -> list[Manifest]:
    """Admit complete, named resource documents in their original order."""
    documents = _load_documents(data, Failure.DATABASE_DOCUMENT)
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
    return _load_documents(data, message="Invalid delegated Argo resource documents")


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


def _inputs(pins: Sequence[Asset], limit: int, staged: records.ReleaseStore | None) -> list[bytes]:
    if staged is None:
        return fetch_assets(_sources(pins), limit=limit)
    return [staged.read(pin["sha256"], limit) for pin in pins]


def database_assets(
    assets: Mapping[str, Asset],
    images: Mapping[str, str],
    *,
    quiet: bool = False,
    staged: records.ReleaseStore | None = None,
) -> dict[str, list[Manifest]]:
    """Stage and parse the database and Kind storage assets."""
    if not quiet:
        sys.stdout.write("Verifying pinned CNPG, Barman, cert-manager and kind storage assets...\n")
        sys.stdout.flush()
    remote = dict(assets)
    documents = {}
    if "kind-storage" in remote:
        documents["kind-storage"] = _kind_storage(remote.pop("kind-storage"), images)
    verified = _inputs(list(remote.values()), MANIFEST_MAX_BYTES, staged) if remote else []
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
        raise DownloadError(Failure.INVENTORY, message="Unexpected networking release inventory")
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
    chart: Asset,
    gateway_api: Asset,
    cilium_crds: Sequence[Asset],
    *,
    staged: records.ReleaseStore | None = None,
    quiet: bool = False,
) -> tuple[bytes, list[Manifest]]:
    """Fetch the reviewed chart and admit the expected Gateway and Cilium CRDs."""
    validate_network_pins(chart, gateway_api, cilium_crds)
    if not quiet:
        sys.stdout.write(
            "Verifying pinned Cilium chart, 22 Cilium CRDs and Gateway API bundle...\n"
        )
        sys.stdout.flush()
    assets = [chart, gateway_api, *cilium_crds]
    data = _inputs(assets, NETWORK_MAX_BYTES, staged)
    _publishers(assets, quiet=quiet)
    try:
        gateway = _load_documents(data[1])
        selected = [item for item in gateway if item["metadata"]["name"] in GATEWAY_CRDS]
        cilium = []
        for item in data[2:]:
            documents = _load_documents(item)
            if len(documents) != 1:
                raise DownloadError(Failure.INVENTORY)
            cilium.extend(documents)
        resources = [*selected, *cilium]
        names = {item["metadata"]["name"] for item in resources}
    except (KeyError, TypeError):
        raise DownloadError(Failure.DOCUMENT) from None
    if (
        len(selected) != 7
        or len(names) != 29
        or any(item.get("kind") != "CustomResourceDefinition" for item in resources)
    ):
        raise DownloadError(
            Failure.INVENTORY, message="Unexpected Gateway/Cilium API manifest inventory"
        )
    return data[0], resources
