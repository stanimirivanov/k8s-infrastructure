"""Public cold bootstrap boundary, independent of provider access."""

from pathlib import Path

from src.k8s_infrastructure_provider import cold_start
from src.k8s_infrastructure_provider.isolated import Target


def test_preview_is_not_installed_acceptance(tmp_path: Path) -> None:
    target = Target("qual-preview", "default", tmp_path, "minimal-demo")
    result = cold_start.preview(target, "qualify")
    assert result["execution"] == "not-performed"
    assert result["installedAcceptance"] is False
    assert result["stage"] == "pre-cilium"


def test_first_sample_failure_retains_owned_partial_evidence(tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock

    import pytest

    from scripts.providers.local_kind.minimal_demo import bootstrap
    from tests.fixtures.host_admission import observation, request

    operations = bootstrap.operations
    target = Target("qual-sample", "default", tmp_path, "minimal-demo")
    value = request()
    value.update(target=target.name, artifactDigest=operations.source_digest())
    observed = observation(value)
    runtime = operations.lifecycle.runtime
    monkeypatch.setattr(runtime, "prerequisites", Mock(return_value="unix:///var/run/docker.sock"))
    monkeypatch.setattr(runtime, "tools", Mock(return_value={}))
    monkeypatch.setattr(runtime, "command", Mock(return_value="[]"))
    monkeypatch.setattr(runtime, "clusters", Mock(return_value=[]))
    monkeypatch.setattr(operations, "cached_image", Mock())
    monkeypatch.setattr(operations, "physical_engine", Mock(return_value={}))
    monkeypatch.setattr(bootstrap.host, "observe", Mock(return_value=observed))
    monkeypatch.setattr(bootstrap.host, "host_id", Mock(return_value=observed["hostId"]))
    monkeypatch.setattr(bootstrap.time, "time", lambda: 1001)
    monkeypatch.setattr(bootstrap.host, "mem_available", Mock(side_effect=OSError("private")))
    prepare = Mock(side_effect=AssertionError("premature creation"))
    monkeypatch.setattr(operations.docker, "prepare", prepare)
    with pytest.raises(ValueError, match="adapter-prepare"):
        operations.qualify(target, value, observed["hostId"])
    prepare.assert_not_called()
    assert operations.lifecycle.state.load(target)["phase"] == "partial"
    receipt = json.loads(bootstrap.artifact_path(target, "bootstrap.json").read_text())
    assert receipt["lastCompletedPhase"] == "ownership-reservation"
    assert receipt["phase"] == "partial"
    assert not receipt["coldBootstrapQualified"]
    assert "private" not in json.dumps(receipt["failure"])
