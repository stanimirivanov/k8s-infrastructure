"""Registered destroy must refuse at the right boundary and preserve prior evidence."""

import json
from pathlib import Path

import pytest

from src.k8s_infrastructure_provider import registered

TARGET = "team/demo"
UTC = "2026-03-01T10:11:12Z"


@pytest.fixture
def attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    registry = tmp_path / "registry"
    monkeypatch.setenv("KIND_REGISTRATIONS", str(registry))
    for directory in (
        "provider",
        "environment",
        "registry",
        "registry/team",
        "registry/.plans",
        "registry/.plans/team",
        "registry/.plans/team/demo",
        "registry/.plans/team/demo/destroy.one",
    ):
        (tmp_path / directory).mkdir(mode=0o700)
    row = {
        "schemaVersion": 1,
        "target": TARGET,
        "clusterName": "demo",
        "context": "kind-demo",
        "daemonId": "fixture",
        "dockerHost": "unix:///nonexistent",
        "declaration": "demo.json",
        "environment": str(tmp_path / "environment"),
        **{key: str(tmp_path / key) for key in ("state", "lock", "kubeconfig")},
    }
    registered.write_receipt(registry / "team/demo.json", json.dumps(row).encode())
    folder = registry / ".plans" / TARGET / "destroy.one"
    registered.write_receipt(folder / "REVIEW.md", b"fixture")
    # Stop at an invalid revision even if the path check is bypassed.
    registered.write_receipt(folder / "binding.json", b'{"environmentRevision":"invalid"}')
    return folder / "saved.tfplan"


def test_wrong_plan(tmp_path: Path, attempt: Path) -> None:
    with pytest.raises(registered.Refusal, match="absolute saved plan path"):
        registered.destroy(
            tmp_path / "provider",
            TARGET,
            str(attempt.with_name("other.tfplan")),
            ("a" * 64, "Reviewer", UTC),
        )


def test_wrong_owner(tmp_path: Path, attempt: Path) -> None:
    receipt = tmp_path / "registry/team/demo.json"
    row = registered.read_receipt(receipt)
    registered.write_receipt(receipt, json.dumps(row | {"target": "other/demo"}).encode())
    before = receipt.read_bytes()
    with pytest.raises(registered.Refusal, match="Invalid target registration"):
        registered.destroy(tmp_path / "provider", TARGET, str(attempt), ("a" * 64, "Reviewer", UTC))
    assert receipt.read_bytes() == before


def test_blank_approver(tmp_path: Path, attempt: Path) -> None:
    with pytest.raises(registered.Refusal, match="single-line approver"):
        registered.destroy(tmp_path / "provider", TARGET, str(attempt), ("a" * 64, "   ", UTC))


def test_noncanonical_time(tmp_path: Path, attempt: Path) -> None:
    with pytest.raises(registered.Refusal, match="UTC approval time"):
        registered.destroy(
            tmp_path / "provider",
            TARGET,
            str(attempt),
            ("a" * 64, "Reviewer", "2026-3-01T10:11:12Z"),
        )


def test_blank_receipt(tmp_path: Path) -> None:
    receipt = tmp_path / "destroy-attempted.json"
    prior = b'{"intent":"destroy"}\n'
    registered.write_receipt(receipt, prior)
    with pytest.raises(registered.Refusal, match="private operation record"):
        registered.write_receipt(receipt, b" \n")
    assert receipt.read_bytes() == prior


def test_shared_receipt(tmp_path: Path) -> None:
    receipt = tmp_path / "destroy-attempted.json"
    prior = b'{"intent":"destroy"}\n'
    registered.write_receipt(receipt, prior)
    alias = tmp_path / "alias"
    alias.hardlink_to(receipt)
    with pytest.raises(registered.Refusal, match="dedicated mode-0600"):
        registered.write_receipt(receipt, b"{}")
    assert receipt.samefile(alias)
    assert receipt.read_bytes() == prior


@pytest.mark.parametrize(
    "raw",
    [
        b'{"privateName":"hidden","privateName":"hidden"}',
        b'{"owner":{"id":1,"id":2}}',
        rb'{"rows":[{"id":1,"\u0069d":2}]}',
        b'{"privateName":"hidden"',
        b"[]",
    ],
)
def test_invalid_receipt_stays_private_and_unchanged(tmp_path: Path, raw: bytes) -> None:
    receipt = tmp_path / "receipt.json"
    registered.write_receipt(receipt, raw)
    with pytest.raises(registered.Refusal, match=r"^Expected one JSON object with unique names\.$"):
        registered.read_receipt(receipt)
    assert receipt.read_bytes() == raw


def test_receipt_names_are_local_to_each_object(tmp_path: Path) -> None:
    receipt = tmp_path / "receipt.json"
    raw = b'\xef\xbb\xbf {"rows":[{"id":1},{"id":2}]}\n'
    registered.write_receipt(receipt, raw)
    assert registered.read_receipt(receipt) == {"rows": [{"id": 1}, {"id": 2}]}
    assert receipt.read_bytes() == raw
