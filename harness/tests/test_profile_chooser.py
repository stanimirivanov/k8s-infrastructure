"""Compare the public route choices with declarations and offline dispatch."""

import json
from pathlib import Path

import pytest

from harness.check_docs import table_rows
from scripts import consumer_kind, iac_pilot
from src.k8s_infrastructure_provider.cli import main

ROOT = Path(__file__).resolve().parents[2]
CLUSTERS = ROOT / "clusters/local-kind"


def routes(heading: str) -> dict[str, str]:
    text = (ROOT / "docs/profile-chooser.md").read_text()
    result = {}
    for name, entry, _limit in table_rows(text, heading=heading):
        profile = name.content.strip("`")
        assert profile not in result
        (link,) = [token for token in entry.children or [] if token.type == "link_open"]
        result[profile] = str(link.attrGet("href"))
    return result


def test_chooser_covers_each_profile_under_its_own_lifecycle() -> None:
    isolated = routes("Isolated targets")
    schema = CLUSTERS / "registered-kind/declaration-v1.schema.json"
    assert set(isolated) == {path.parent.name for path in CLUSTERS.glob("*/profile.yaml")}
    assert set(isolated) == set(consumer_kind.PROFILES)
    assert set(routes("Registered targets")) == set(
        json.loads(schema.read_text())["properties"]["profile"]["enum"]
    )
    assert set(routes("Rehearsal aliases")) == set(iac_pilot.PROFILES)
    assert isolated["minimal-demo"] == "minimal-preparation.md"
    assert isolated["isolated-network-transition-test-local"] == (
        "retained-profile-transition.md#minimal-disposable-testing"
    )


def test_disposable_and_pinned_readers_take_different_routes(tmp_path: Path, capsys) -> None:
    profile = "isolated-network-local"
    assert routes("Isolated targets")[profile] == (
        "isolated-local-consumers.md#first-disposable-installation"
    )
    assert routes("Consumer pin") == {"perfeng-local": "local-kind.md#current-ownership-boundary"}
    args = [
        "up",
        "--docker-context",
        "default",
        "--state-root",
        str(tmp_path),
        "--profile",
        profile,
        "--https-port",
        "18443",
        "--consumer",
    ]
    assert consumer_kind.main([*args, "sandbox"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["cluster"] == "sandbox-local"
    assert preview["execution"] == "not-performed"
    assert consumer_kind.main([*args, "perfeng"]) != 0
    assert "Reserved" in capsys.readouterr().out
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("alias", ["pilot", "retained-434"])
def test_alias_previews_only_its_named_rehearsal(alias: str, capsys) -> None:
    assert alias in routes("Rehearsal aliases")
    assert main(["preview", "preflight", "--profile", alias]) == 0
    target, _ = iac_pilot.PROFILES[alias]
    assert target in capsys.readouterr().out
    assert target in (ROOT / "docs/profile-chooser.md").read_text()
