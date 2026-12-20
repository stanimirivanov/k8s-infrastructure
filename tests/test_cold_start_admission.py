"""Refuse stale evidence and malformed private inputs before launching kind."""

import json
from unittest.mock import Mock

import pytest

from scripts.providers.local_kind.minimal_demo import bootstrap as cli
from scripts.providers.local_kind.minimal_demo import preparation
from src.k8s_infrastructure_provider import cold_start
from src.k8s_infrastructure_provider.isolated import Target
from tests.fixtures.host_admission import observation, request


@pytest.fixture
def target(tmp_path):
    return Target("qual-replay", "default", tmp_path, "minimal-demo")


@pytest.mark.parametrize(
    "args",
    [
        ["create"],
        ["create", "--phase", "database"],
        ["create", "--selection", "extra"],
        ["prepare"],
        ["stage-images"],
        ["source-digest", "--inventory", "extra"],
    ],
)
def test_bad_flags_are_safe_json(args, capsys):
    assert cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)["failure"] == {
        "phase": "preflight",
        "category": "invalid-configuration",
    }


def test_cli_digest_and_previews_match_bound_operations(target, capsys):
    assert cli.main(["source-digest"]) == 0
    assert capsys.readouterr().out.strip() == cli.operations.source_digest()
    flags = [
        "--consumer",
        target.consumer,
        "--docker-context",
        "default",
        "--state-root",
        str(target.state_root),
    ]
    for action in ("create", "qualify", "down"):
        assert cli.main([action, *flags]) == 0
        assert json.loads(capsys.readouterr().out) == cold_start.preview(target, action)
        assert cli.main([action, *flags, "--execute"]) == 1
        assert json.loads(capsys.readouterr().out)["failure"]["category"] == "invalid-configuration"
    assert not target.directory.exists()


def test_wrong_profile_or_worker_cannot_be_substituted(tmp_path, target):
    provider = cli.operations
    wrong = Target("qual-wrong", "default", tmp_path)
    with pytest.raises(ValueError, match="minimal-demo"):
        provider.create(wrong, {}, "boot")
    with pytest.raises(ValueError, match="minimal-demo"):
        provider.down(wrong, wrong.name)
    with pytest.raises(ValueError, match="HTTPS"):
        provider.network_bootstrap(target, {}, "boot")
    from dataclasses import replace

    with pytest.raises(ValueError, match="profile source"):
        replace(
            provider, docker=replace(provider.docker, profiles=replace(provider.docker.profiles))
        )


@pytest.mark.parametrize(
    "reason", ["stale", "low", "present", "prior", "daemon-timeout", "observation-timeout"]
)
def test_failed_fresh_admission_never_reserves_or_launches(reason, target, monkeypatch):
    provider = cli.operations
    runtime = provider.lifecycle.runtime
    value = request()
    value.update(target=target.name, artifactDigest=provider.source_digest())
    observed = observation(value)
    if reason == "low":
        observed["memAvailableBytes"] = 0
    if reason == "prior":
        target.directory.mkdir()
        cli.artifact_path(target, "bootstrap.pending").touch()
    monkeypatch.setattr(cli.time, "time", lambda: 2000 if reason == "stale" else 1001)
    monkeypatch.setattr(cli.host, "host_id", lambda: observed["hostId"])
    monkeypatch.setattr(cli.host, "observe", Mock(return_value=observed))
    monkeypatch.setattr(runtime, "prerequisites", Mock(return_value="unix:///socket"))
    monkeypatch.setattr(runtime, "command", Mock(return_value="[]"))
    monkeypatch.setattr(runtime, "tools", Mock(return_value={}))
    monkeypatch.setattr(
        runtime, "clusters", Mock(return_value=[target.name] if reason == "present" else [])
    )
    monkeypatch.setattr(provider, "cached_image", Mock())
    monkeypatch.setattr(provider, "physical_engine", Mock(return_value={}))
    short = {"daemon-timeout": 15, "observation-timeout": 30}.get(reason)
    monkeypatch.setattr(
        provider.commands, "remaining_timeout", lambda cap=None: 1 if cap == short else 100
    )
    reserve = Mock(side_effect=AssertionError("premature reservation"))
    monkeypatch.setattr(provider.lifecycle.state, "reserve", reserve)
    with pytest.raises(
        ValueError, match="target-absence" if reason == "present" else "physical-admission"
    ):
        provider.qualify(target, value, observed["hostId"])
    reserve.assert_not_called()


def test_bounded_private_json_refuses_shared_oversized_and_duplicate_inputs(tmp_path):
    path = tmp_path / "selection"
    path.write_text('{"a":1}')
    path.chmod(0o600)
    assert preparation.private_json(path, limit=7) == {"a": 1}
    with pytest.raises(ValueError, match="size limit"):
        preparation.private_json(path, limit=6)
    alias = tmp_path / "alias"
    alias.symlink_to(path)
    with pytest.raises(ValueError, match="canonical"):
        preparation.private_json(alias)
    path.write_text('{"a":1,"a":2}')
    with pytest.raises(ValueError, match="Duplicate"):
        preparation.private_json(path)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="private ordinary"):
        preparation.private_json(path)


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"version": True}, "fields"),
        ({"hostId": None}, "values"),
        ({"dockerEndpoint": "tcp://remote"}, "daemon"),
    ],
)
def test_invalid_selection_never_probes_git(tmp_path, change, reason):
    data: dict[str, object] = dict.fromkeys(preparation.SELECTION_FIELDS, "")
    data.update(version=1)
    data.update(change)
    path = tmp_path / "selection"
    path.write_text(json.dumps(data))
    path.chmod(0o600)
    with pytest.raises(ValueError, match=reason):
        preparation.private_selection(path)


def test_reviewed_checkout_rejects_non_repository_and_git_filters(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="Git checkout"):
        preparation.reviewed_checkout(tmp_path, {})
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(
        cold_start.compat.preparation, "git_output", Mock(return_value=b"filter.custom.clean")
    )
    with pytest.raises(ValueError, match="filters"):
        preparation.reviewed_checkout(tmp_path, {})


def test_artifact_redirect_and_invalid_cap_evidence_fail_closed(tmp_path, target):
    with pytest.raises(ValueError, match="Unknown"):
        cli.artifact_path(target, "../path")
    target.directory.mkdir()
    cli.artifact_path(target, "bootstrap.json").symlink_to(tmp_path / "foreign")
    with pytest.raises(ValueError, match="Redirected"):
        cli.artifact_path(target, "bootstrap.json")
    with pytest.raises(ValueError, match="allocatable"):
        cli.check_allocatable({}, target, "incarnation")
    (tmp_path / "cpu.max").write_text("100000 100000")
    (tmp_path / "memory.max").write_text("123")
    with pytest.raises(ValueError, match="caps"):
        cli.kernel_metrics(tmp_path, 456)
    (tmp_path / "memory.peak").write_text("456")
    (tmp_path / "memory.events").write_text("oom 0\noom_kill 0")
    value = {
        "memory": [{"id": "tools", "kind": "tooling", "cgroup": str(tmp_path), "limitBytes": 456}]
    }
    assert cli.tooling_metrics(value)[0]["lifetimeMemoryPeakBytes"] == 456
    (tmp_path / "memory.events").write_text("oom 1\noom_kill 0")
    with pytest.raises(ValueError, match="OOM"):
        cli.tooling_metrics(value)


def test_selection_accounts_must_be_complete_and_absolute(target, tmp_path):
    value = request()
    value["memory"][2]["cgroup"] = str(tmp_path)
    digest = "sha256:" + "b" * 64
    selection = dict(
        value,
        toolingCgroupIds={"tools": digest},
        diskPhysicalIds={item["id"]: digest for item in value["disk"]},
    )
    assert preparation.request_for(selection, target)["target"] == target.name
    with pytest.raises(ValueError, match="identities"):
        preparation.request_for(dict(selection, diskPhysicalIds={}), target)
    value["memory"][2]["cgroup"] = "relative"
    with pytest.raises(ValueError, match="absolute"):
        preparation.request_for(selection, target)


def test_refuse_attempt_and_daemon_store_aliases(tmp_path):
    info = tmp_path.stat()
    with pytest.raises(ValueError, match="directory changed"):
        preparation.verify_directory(tmp_path / "gone", info)
    item = {"category": "images", "path": str(tmp_path), "limitBytes": 1}
    with pytest.raises(ValueError, match="disjoint"):
        cli.verify_stores({"disk": [item]}, None, {"images": [tmp_path]})
