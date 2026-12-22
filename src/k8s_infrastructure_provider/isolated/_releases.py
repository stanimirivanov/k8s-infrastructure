"""Bind creation and staging to the exact disposable release declarations."""

import hashlib
import json
from pathlib import Path
from typing import Any

from ._profile import Target
from ._state import read_bounded

type Document = dict[str, Any]

# Bind the installed decision to the exact reviewed checkout inputs, even offline.
INPUTS = {
    "network": (
        "releases.json",
        "adc99e85431a74a89d6f3891691f87735a6aa18e4493fb8269acde7528ac65dc",
    ),
    "values": (
        "cilium-values.yaml",
        "86c8843744e42235a9e86238506292937c547ea3b15a17bd79faf72bd4100487",
    ),
    "database": (
        "database/releases.json",
        "6d6d31334298c3dc85c3f4137247b1c3925ef0db19cd67e7fdcb187da22b9846",
    ),
}


def reviewed(path: Path, digest: str) -> str:
    """Check the selected declaration before decoding it."""
    text = read_bounded(path)
    if hashlib.sha256(text.encode()).hexdigest() != digest:
        raise ValueError("Release declarations differ from the selected provider")
    return text


def release_declarations(root: Path) -> tuple[Document, Document]:
    """Load exact release inputs before any staging transfer."""
    checked = {key: reviewed(root / name, digest) for key, (name, digest) in INPUTS.items()}
    return json.loads(checked["network"]), json.loads(checked["database"])


def inspect_releases(target: Target, root: Path, observed: Document) -> None:
    """Refuse a partial, redirected or corrupt set before reserving cluster state."""
    store = target.release_cache
    if store is None:
        observed["releaseInputs"] = "not-staged"
        return
    network, database = release_declarations(root)
    for pin in [network["cilium"], network["gateway"], *network["ciliumCRDs"]]:
        store.read(pin["sha256"], store.network_limit)
    for name, pin in database["assets"].items():
        if name != "kind-storage":
            store.read(pin["sha256"], store.manifest_limit)
    observed["releaseInputs"] = "digests-verified"
