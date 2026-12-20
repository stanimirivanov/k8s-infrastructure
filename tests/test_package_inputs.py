"""Refuse unsafe inputs at public package boundaries before external work."""

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest
import yaml

from src.k8s_infrastructure_provider import assets, sources
from tests.fixtures.delegated_argo import fixture_assets


@pytest.mark.parametrize("path", ["src", "src/package/file.py"])
def test_archive_rejects_linked_sources(tmp_path: Path, path: str) -> None:
    link = tmp_path / path
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError, match="Linked provider"):
        list(sources.source_paths(tmp_path))


def test_reviewed_tree_rejects_a_non_blob_and_archive_link(tmp_path: Path) -> None:
    assert sources.archive_errors(tmp_path, b"160000 commit 0123\tsrc/project\0") == [
        "src/project: expected a regular Git file"
    ]
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode="w") as archive:
        entry = tarfile.TarInfo("src/link")
        entry.type = tarfile.SYMTYPE
        entry.linkname = "outside"
        archive.addfile(entry)
    with pytest.raises(ValueError, match="regular files"):
        sources.extract_reviewed_archive(content.getvalue(), tmp_path, b"")
    assert not (tmp_path / "src").exists()


@pytest.mark.parametrize(
    ("url", "digest", "failure"),
    [
        ("https://github.com/x\n", "a" * 64, assets.Failure.URL),
        ("https://[broken", "a" * 64, assets.Failure.URL),
        ("https://github.com/x", "bad", assets.Failure.DIGEST),
    ],
)
def test_invalid_transfer_refused_before_worker(
    url: str, digest: str, failure: assets.Failure
) -> None:
    with pytest.raises(assets.DownloadError) as caught:
        assets.fetch_assets([(url, digest)], limit=100)
    assert caught.value.failure is failure


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("count", "inventory"),
        ("version", "versions"),
        ("chart", "official"),
        ("duplicate", "duplicate"),
        ("foreign", "Foreign"),
    ],
)
def test_release_requires_all_reviewed_sources(change: str, message: str) -> None:
    release = json.loads(
        Path("clusters/local-kind/isolated-network-local/releases.json").read_bytes()
    )
    chart, gateway, crds = release["cilium"], release["gateway"], release["ciliumCRDs"]
    if change == "count":
        crds.pop()
    elif change == "version":
        chart["version"] = "latest"
    elif change == "chart":
        chart["url"] = "https://example.invalid/chart"
    elif change == "duplicate":
        crds[1] = crds[0]
    else:
        crds[0]["url"] = "https://example.invalid/crd"
    with pytest.raises(ValueError, match=message):
        assets.validate_network_pins(chart, gateway, crds)


def test_argo_shared_inventory_and_render_target_are_bound() -> None:
    docs = fixture_assets()["workflows"]
    with pytest.raises(ValueError, match="CRD inventory"):
        assets.shared_argo_apis(docs[1:], workflows=True)
    with pytest.raises(ValueError, match="priority class"):
        assets.shared_argo_apis([d for d in docs if d["kind"] != "PriorityClass"], workflows=True)
    with pytest.raises(ValueError, match="controller target"):
        assets.render_argo_controllers(
            docs, consumer="alpha", namespace="beta-workflow-system", workflows=True
        )


@pytest.mark.parametrize(
    ("kind", "field", "value", "message"),
    [
        ("CustomResourceDefinition", "metadata", {"name": "other"}, "CRD inventory"),
        ("Role", "metadata", {"name": "other"}, "roles changed"),
        ("Role", "rules", [{"verbs": ["*"]}], "inventory"),
        ("ServiceAccount", "metadata", {"name": "other"}, "inventory"),
        ("ConfigMap", "metadata", {"name": "other", "namespace": "other"}, "inventory"),
        ("RoleBinding", "metadata", {"name": "other"}, "bindings changed"),
        ("RoleBinding", "subjects", [], "namespace-scoped"),
        ("Service", "spec", {"type": "LoadBalancer"}, "remain internal"),
        (
            "Deployment",
            "spec",
            {"template": {"spec": {"containers": [{"args": []}]}}},
            "pinned and namespaced",
        ),
    ],
)
def test_matching_digest_does_not_authorize_workflow_drift(
    kind: str, field: str, value: object, message: str
) -> None:
    docs = fixture_assets()["workflows"]
    next(d for d in docs if d["kind"] == kind)[field] = value
    data = yaml.safe_dump_all(docs).encode()
    with pytest.raises(assets.DownloadError, match=message) as caught:
        assets.validate_manifest(
            data, {"version": "v4.1.5", "sha256": hashlib.sha256(data).hexdigest()}
        )
    assert caught.value.failure is assets.Failure.INVENTORY


def test_workflow_selection_and_byte_limit_precede_digest() -> None:
    with pytest.raises(ValueError, match="release selection"):
        assets.validate_selection({})
    with pytest.raises(assets.DownloadError) as caught:
        assets.validate_manifest(b"x" * (16 * 1024 * 1024 + 1), {})
    assert caught.value.failure is assets.Failure.SIZE
