"""Check the operator decision table and the version boundaries it describes offline."""

import json
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from harness.check_docs import table_rows
from scripts.local_kind import NODE_IMAGE
from scripts.providers.local_kind.profile import PROFILES, Target, load_profile
from scripts.providers.local_kind.runtime import operations

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs/kubernetes-maintenance.md"


def rows(heading: str) -> dict[str, list[str]]:
    return {
        cells[0].content: [cell.content for cell in cells[1:]]
        for cells in table_rows(GUIDE.read_text(), heading=heading)
    }


@pytest.mark.parametrize(
    ("case", "owner", "decision"),
    [
        ("New patch on a supported minor", "Infrastructure", "Review a fresh patch candidate"),
        ("Minor approaching maintenance", "Infrastructure", "Qualify a successor minor"),
        ("Consumer with a pinned provider", "Consumer owner", "Keep the original selection"),
        ("Minor past end of life", "Operations", "Stop new installations"),
    ],
)
def test_operator_decisions(case: str, owner: str, decision: str) -> None:
    assert rows("Choose the next action")[case][:2] == [owner, decision]


def test_documented_baseline_matches_current_declarations() -> None:
    baseline = rows("Current checkout")
    kind, image = baseline["Isolated profiles"]
    assert image.strip("`") == NODE_IMAGE
    for name in PROFILES:
        profile = load_profile(name=name)
        assert profile["nodeImage"] == NODE_IMAGE
        assert profile["kindVersion"] == kind
    cluster = ROOT / "clusters/local-kind/perfeng-local/cluster-config.yaml"
    assert {node["image"] for node in yaml.safe_load(cluster.read_text())["nodes"]} == {NODE_IMAGE}
    tools = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["harness"]["renderers"]
    assert baseline["Controller renderer"] == [tools["kubectl"], tools["kustomize"]]


@pytest.mark.parametrize("minor", [33, 34, 35, 36, 37])
def test_documented_client_window_matches_isolated_runtime(tmp_path: Path, minor: int) -> None:
    target = Target("sample", "default", tmp_path)
    version = f"v1.{minor}.1"
    replies = {
        "kubectl": json.dumps({"clientVersion": {"gitVersion": version}}),
        "kind": "kind v0.31.0",
        "docker": "{}",
    }
    runtime = replace(operations, command=lambda _, argv: replies[argv[0]])
    allowed = rows("Current checkout")["Isolated kubectl"][0].split(", ")
    if f"1.{minor}" in allowed:
        assert runtime.tools(target)["kubectl"] == version
    else:
        with pytest.raises(ValueError, match="adjacent minor"):
            runtime.tools(target)
