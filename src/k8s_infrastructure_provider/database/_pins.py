"""Validate and preview database pins with no network or optional imports."""

import json
import re
import sys
from typing import Any

type Document = dict[str, Any]


STORAGE_CLASS = "local-retained"
STORAGE_SETTINGS = {
    "provisioner": "rancher.io/local-path",
    "reclaimPolicy": "Retain",
    "volumeBindingMode": "WaitForFirstConsumer",
    "allowVolumeExpansion": False,
}
CHECKOUT_SUT = {"perfeng.io/node-type": "sut"}


def release_selection(data: bytes | str) -> Document:
    """Require versioned upstream assets and immutable helper images."""
    value: Document = json.loads(data)
    sources = {
        "cnpg": "https://raw.githubusercontent.com/cloudnative-pg/cloudnative-pg/v{v}/releases/cnpg-{v}.yaml",
        "barman": "https://github.com/cloudnative-pg/plugin-barman-cloud/releases/download/v{v}/manifest.yaml",
        "cert-manager": "https://github.com/cert-manager/cert-manager/releases/download/v{v}/cert-manager.yaml",
        "kind-storage": "https://raw.githubusercontent.com/kubernetes-sigs/kind/v{v}/pkg/build/nodeimage/const_storage.go",
    }
    if set(value) != {"assets", "images"} or set(value["assets"]) != set(sources):
        raise ValueError("Unexpected database asset inventory")
    for name, asset in value["assets"].items():
        if (
            set(asset) != {"version", "url", "sha256"}
            or not re.fullmatch(r"\d+\.\d+\.\d+", asset["version"])
            or asset["url"] != sources[name].format(v=asset["version"])
            or not re.fullmatch(r"[a-f0-9]{64}", asset["sha256"])
        ):
            raise ValueError("Database assets require official versioned URLs and SHA-256")
    repositories = {
        "cnpg": "ghcr.io/cloudnative-pg/cloudnative-pg",
        "barman": "ghcr.io/cloudnative-pg/plugin-barman-cloud",
        "sidecar": "ghcr.io/cloudnative-pg/plugin-barman-cloud-sidecar",
        "postgres": "ghcr.io/cloudnative-pg/postgresql",
        "cert-manager": "quay.io/jetstack/cert-manager-controller",
        "cert-manager-cainjector": "quay.io/jetstack/cert-manager-cainjector",
        "cert-manager-webhook": "quay.io/jetstack/cert-manager-webhook",
        "acme-solver": "quay.io/jetstack/cert-manager-acmesolver",
        "kind-provisioner": "docker.io/kindest/local-path-provisioner",
        "kind-helper": "docker.io/kindest/local-path-helper",
    }
    if set(value["images"]) != set(repositories):
        raise ValueError("Unexpected database runtime image inventory")
    for name, repository in repositories.items():
        if not re.fullmatch(
            rf"{re.escape(repository)}:[\w.-]+@sha256:[a-f0-9]{{64}}", value["images"][name]
        ):
            raise ValueError("Database runtime images require reviewed repositories and digests")
    return value


def checkout_selection(
    profile_data: bytes | str, release: Document, network_data: bytes | str, cluster: str
) -> Document:
    """Describe the exact reviewed checkout inputs also used by bootstrap."""
    profile = json.loads(profile_data)
    if set(profile) != {"postgresImage"} or not re.fullmatch(
        r"ghcr\.io/cloudnative-pg/postgresql:17\.[0-9]+-[0-9]{12}-standard-trixie@sha256:[a-f0-9]{64}",
        profile["postgresImage"],
    ):
        raise ValueError("Checkout qualification requires a pinned PostgreSQL 17 image")
    retention_image = json.loads(network_data)["probes"]["client"]
    if not re.fullmatch(
        r"docker\.io/curlimages/curl:\d+\.\d+\.\d+@sha256:[a-f0-9]{64}", retention_image
    ):
        raise ValueError("Checkout retention requires a pinned probe image")
    inherited = ("kind-provisioner", "kind-helper")
    return {
        "enabled": True,
        "assets": release["assets"],
        "images": {
            name: image for name, image in release["images"].items() if name not in inherited
        }
        | {"postgres": profile["postgresImage"], "retentionProbe": retention_image},
        "inheritedKindStorage": {
            "referenceImagePins": {name: release["images"][name] for name in inherited},
            "expectedImageTags": {
                name: release["images"][name].split("@")[0] for name in inherited
            },
            "liveCheck": "compare inherited configuration and image tags; no live image digest attestation",
        },
        "storage": {
            **STORAGE_SETTINGS,
            "name": STORAGE_CLASS,
            "defaultClass": False,
            "accessModes": ["ReadWriteOnce"],
            "capacityReserved": False,
            "requestedCapacityHardEnforced": False,
        },
        "placement": {
            "certManager": cluster + "-control-plane",
            "cnpg": cluster + "-worker2",
            "barman": cluster + "-worker2",
            "postgresAndRetentionFixtures": cluster + "-worker2",
        },
    }


def preview(args: list[str]) -> int:
    """Print the validated review for the registered launcher."""
    try:
        profile, release_data, network, cluster = args
        sys.stdout.write(
            json.dumps(
                checkout_selection(profile, release_selection(release_data), network, cluster),
                indent=2,
            )
            + "\n"
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return 1
    return 0
