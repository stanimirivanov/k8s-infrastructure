"""Partial node creation is recoverable only through the recorded immutable IDs."""

import json
from unittest.mock import Mock

import pytest

from scripts.providers.local_kind.minimal_demo import bootstrap
from src.k8s_infrastructure_provider.isolated import Target


@pytest.mark.parametrize(
    ("scenario", "reason"),
    [
        ("foreign", "Foreign partial"),
        ("claim", "lacks immutable ID"),
        ("endpoint", "endpoint changed"),
        ("replaced", "Immutable removal"),
        ("survivor", "containers remain"),
        ("bad-lock", "private target lock"),
        ("absent", None),
    ],
)
def test_recovery_preflights_every_survivor_and_keeps_the_receipt(
    tmp_path, monkeypatch, scenario, reason
):
    provider = bootstrap.operations
    target = Target("qual-recover", "default", tmp_path, "minimal-demo", 18443)
    endpoint = "unix:///socket"
    state = provider.lifecycle.state
    owner = state.reserve(target, endpoint)
    directory = bootstrap.artifact_path(target, "bounded-docker")
    directory.mkdir()
    if scenario == "bad-lock":
        bootstrap.artifact_path(target, "network.lock").write_text("unexpected")
    for role, letter in (("control-plane", "a"), ("worker", "b")):
        name = f"{target.name}-{role}"
        (directory / f"{name}.claim").touch()
        if scenario == "claim" and role == "worker":
            continue
        entry = dict(
            name=name,
            target=target.name,
            nonce="stale" if scenario == "foreign" else owner["nonce"],
            id=letter * 64,
        )
        (directory / f"{name}.json").write_text(json.dumps(entry))
    original = {"phase": "partial", "nonce": owner["nonce"]}
    bootstrap.write_receipt(target, original)
    runtime = provider.lifecycle.runtime
    monkeypatch.setattr(
        runtime,
        "prerequisites",
        Mock(return_value="unix:///foreign" if scenario == "endpoint" else endpoint),
    )

    def inspect(target, identifier, name):
        return {
            "id": "c" * 64 if scenario == "replaced" and name.endswith("-worker") else identifier
        }

    monkeypatch.setattr(runtime, "inspect_node", inspect)
    ids = "a" * 64 + "\n" + "b" * 64
    readbacks = iter(["" if scenario == "absent" else ids, ids if scenario == "survivor" else ""])
    removed = []

    def command(target, args):
        if args[3] == "ps":
            return next(readbacks)
        assert args[3:6] == ["rm", "--force", "--volumes"]
        removed.append(args[-1])
        return ""

    monkeypatch.setattr(runtime, "command", command)
    if reason:
        with pytest.raises(ValueError, match=reason):
            provider.down(target, target.name)
        assert json.loads(bootstrap.artifact_path(target, "bootstrap.json").read_text()) == original
    else:
        assert provider.down(target, target.name)["phase"] == "removed"
    assert removed == (["a" * 64, "b" * 64] if scenario == "survivor" else [])
    assert target.path("owner.json").exists()
