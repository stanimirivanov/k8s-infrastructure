"""Exercise reference policy independently of the approved wiring digest."""

import hashlib
import json
from pathlib import Path

import pytest

from harness.sprawl import _actions_findings
from harness.tests.checkout import HarnessCheckout


def _approved(ref: str) -> dict:
    fingerprint = hashlib.sha256(json.dumps({"uses": ref}).encode()).hexdigest()
    return {"build / install": {"kind": "declarative", "command": ref, "sha256": fingerprint}}


def _step(tmp_path: Path, ref: str, comment: str = "") -> list[str]:
    path = tmp_path / "workflow.yml"
    path.write_text(
        f"jobs:\n  build:\n    steps:\n      - id: install\n        uses: '{ref}'{comment}\n"
    )
    return _actions_findings(path, _approved(ref), composite=False)


@pytest.mark.parametrize("ref", ["example/tool@v1", "example/tool@main", "example/tool@123abcd"])
def test_wiring_approval_cannot_authorize_mutable_steps(tmp_path: Path, ref: str) -> None:
    assert "full commit SHA" in str(_step(tmp_path, ref, " # v1.2.3"))


@pytest.mark.parametrize("comment", ["", " # latest", " # v1", " # unrelated v1.2.3"])
def test_release_comment_belongs_to_the_reference(tmp_path: Path, comment: str) -> None:
    assert "release comment" in str(_step(tmp_path, "example/tool@" + "a" * 40, comment))


@pytest.mark.parametrize(
    "ref",
    [
        "./.github/actions/local",
        "docker://ghcr.io/owner/task@sha256:" + "f" * 64,
        "docker://alpine:3@sha256:" + "f" * 64,
    ],
)
def test_reviewed_local_and_digest_references(tmp_path: Path, ref: str) -> None:
    assert not _step(tmp_path, ref)


@pytest.mark.parametrize(
    "ref",
    [
        "./../escape",
        "./tool@main",
        "docker://alpine:latest",
        "docker://alpine@" + "a" * 40,
        "docker://alpine@sha256:abc",
    ],
)
def test_unsafe_local_and_image_references(tmp_path: Path, ref: str) -> None:
    assert _step(tmp_path, ref)


def test_docker_action_separates_local_builds_and_remote_images(tmp_path: Path) -> None:
    path = tmp_path / "action.yaml"
    for image, valid in (
        ("Dockerfile", True),
        ("../Dockerfile", False),
        ("docker://alpine:latest", False),
        ("docker://alpine@sha256:" + "f" * 64, True),
    ):
        path.write_text(f"runs:\n  using: docker\n  image: {image}\n")
        assert bool(_actions_findings(path, {}, composite=True)) != valid


def test_reviewed_dependency_update_still_checks_semantic_wiring(tmp_path: Path) -> None:
    updated = "owner/project/path@" + "b" * 40
    assert not _step(tmp_path, updated, " # v2.1.1")
    path = tmp_path / "workflow.yml"
    path.write_text(path.read_text() + "        with:\n          new-input: true\n")
    assert "changed Actions wiring" in str(
        _actions_findings(path, _approved(updated), composite=False)
    )


@pytest.mark.parametrize(
    "ref",
    [
        "owner/project/.github/workflows/reuse.yml@main",
        "owner/project/.github/workflows/reuse.yml@" + "b" * 40,
    ],
)
def test_reusable_job_checks_the_scalar_not_nearby_comments(tmp_path: Path, ref: str) -> None:
    path = tmp_path / "reuse.yaml"
    path.write_text(f"jobs:\n  reuse:\n    uses: {ref}\n    # v2.1.1\n")
    findings = _actions_findings(path, {}, composite=False)
    assert any("line 3:" in finding for finding in findings)


@pytest.mark.integration
class NestedActionTests(HarnessCheckout):
    def test_nested_composite_is_inspected_outside_the_default_directory(self) -> None:
        path = self.checkout / "tools/nested/action.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("runs:\n  using: composite\n  steps:\n    - uses: example/setup@main\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("tools/nested/action.yaml: line 4: expected a full commit SHA", result.stderr)
