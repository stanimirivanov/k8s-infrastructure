"""Refuse incomplete cache, storage and attempt evidence at the provider boundary."""

import json
from dataclasses import replace
from unittest.mock import patch

import pytest

from scripts.providers.local_kind.minimal_demo import bootstrap, image_staging
from src.k8s_infrastructure_provider import image_staging as images
from tests import test_minimal_staging as fixtures


@pytest.fixture
def attempt():
    case = fixtures.ReviewedImageStagingTests()
    case.setUp()
    try:
        case.prepare_attempt()
        case.fake_provider()
        yield case
    finally:
        case.doCleanups()


def test_selected_catalog_and_provider_cannot_diverge(tmp_path):
    operation = image_staging.operations
    assert isinstance(operation, images.Staging)
    with pytest.raises(ValueError, match="same source"):
        replace(operation, catalog=replace(operation.catalog, root=tmp_path))
    operation.catalog.verify_rendered_images("network", fixtures.PHASE_INVENTORIES["network"])
    with pytest.raises(ValueError, match="differs"):
        operation.catalog.verify_rendered_images("network", {})


@pytest.mark.parametrize("size", [8191, 8192, 8193])
def test_inventory_byte_limit(attempt, size):
    data = attempt.inventory.read_bytes()
    attempt.inventory.write_bytes(data.ljust(size))
    code, result = attempt.invoke()
    assert code == int(size > 8192)
    assert result.get("status") == ("preview" if size <= 8192 else None)
    assert not attempt.calls


@pytest.mark.parametrize("refs", [[fixtures.IMAGE] * 2, [fixtures.IMAGE] * 17, None])
def test_invalid_role_lists_cannot_start_commands(attempt, refs):
    attempt.write(attempt.inventory, {"worker": refs, "control-plane": []})
    code, result = attempt.invoke()
    assert code == 1 and result["failure"]["phase"] == "phase-inventory"
    assert not attempt.calls


@pytest.mark.parametrize("count", [255, 256, 257])
def test_cache_inventory_limit_before_pull(attempt, count):
    original = attempt.runtime_image

    def inventory(node, args):
        if "images" in args:
            records = json.loads(original(node, args))["images"]
            records.extend({"id": fixtures.CONFIG} for _ in range(count - len(records)))
            return json.dumps({"images": records})
        return original(node, args)

    with patch.object(attempt, "runtime_image", side_effect=inventory):
        code, result = attempt.execute()
    assert code == int(count > 256)
    if code:
        assert result["failure"]["phase"] == "image-cache"
    assert not any("pull" in args for args in attempt.calls)


@pytest.mark.parametrize(
    "records",
    [
        None,
        [{"id": fixtures.CONFIG, "repoTags": [None]}],
        [{"id": fixtures.CONFIG, "repoDigests": [fixtures.REPO_DIGEST]}] * 2,
    ],
)
def test_ambiguous_cache_is_not_a_miss(attempt, records):
    with patch.object(attempt, "runtime_image", return_value=json.dumps({"images": records})):
        code, result = attempt.execute()
    assert code == 1 and result["failure"]["phase"] == "image-cache"
    assert not any("pull" in args for args in attempt.calls)


@pytest.mark.parametrize(
    "available",
    [10 * fixtures.GIB - 1, 38 * fixtures.GIB - 1, 38 * fixtures.GIB, 38 * fixtures.GIB + 1],
)
def test_disk_floor_and_shared_allowance_before_cache_access(attempt, available):
    attempt.available = available
    code, result = attempt.execute()
    assert code == int(available < 38 * fixtures.GIB)
    if code:
        assert result["failure"]["category"] == "resource-floor"
        assert not any("crictl" in args for args in attempt.calls)


@pytest.mark.parametrize(
    ("name", "field"),
    [
        ("admission.json", "liveAdmission"),
        ("admission-request.json", "target"),
        ("bootstrap.json", "nodes"),
        ("bootstrap.json", "kernelEvidence"),
        ("bootstrap.json", "admission"),
    ],
)
def test_damaged_preparation_cannot_be_reviewed(attempt, name, field):
    path = (
        bootstrap.artifact_path(attempt.target, name)
        if name == "bootstrap.json"
        else attempt.attempt / name
    )
    data = json.loads(path.read_bytes())
    del data[field]
    attempt.write(path, data)
    code, result = attempt.invoke()
    assert code == 1 and result["failure"]["phase"] == "attempt-binding"
    assert not attempt.calls


@pytest.mark.parametrize("damage", ["nonce", "kubernetesNodeUids", "pendingPull"])
def test_changed_prior_evidence_blocks_empty_cache(attempt, damage):
    code, first = attempt.execute()
    assert code == 0
    attempt.cache.clear()
    attempt.write(attempt.attempt / first["receipt"], {**first, damage: None})
    code, result = attempt.execute()
    assert code == 1 and result["failure"]["phase"] == "prior-phase-receipts"
    assert not any("pull" in args for args in attempt.calls)


def test_wrong_digest_on_inspect_cannot_publish_success(attempt):
    original = attempt.runtime_image

    def readback(node, args):
        attempt.bad_digest = "inspecti" in args
        return original(node, args)

    with patch.object(attempt, "runtime_image", side_effect=readback):
        code, result = attempt.execute()
    assert code == 1 and result["failure"]["phase"] == "image-readback"
    assert not any("pull" in args for args in attempt.calls)
