"""Keep the dated shortlist reproducible without making it an install selection."""

from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from harness.check_docs import table_rows
from scripts.capabilities.database import assets
from scripts.providers.local_kind.profile import Target, operations
from scripts.providers.local_kind.runtime import operations as runtime
from tests.test_consumer_kind import ready

REPORT = Path(__file__).resolve().parents[2] / "docs/evaluations/kubernetes-candidates.md"
PROFILE = "isolated-network-local"


@pytest.mark.parametrize(
    ("version", "digest"),
    [
        ("1.35.8", "07b2536e30b803ed61d1677a79df6115f798ce64c80f9e22f6ed45afd09323c0"),
        ("1.36.4", "099e049362a1526b2db71494e1947aae99bd16290d7c895f2b7ea312e3cbfaed"),
    ],
)
def test_candidate_preview_preserves_limits_and_cannot_replace_baseline(
    tmp_path: Path, version: str, digest: str
) -> None:
    rows = {
        row[0].content: [cell.content.strip("`") for cell in row[1:]]
        for row in table_rows(REPORT.read_text(), heading="Fresh profile comparison")
    }
    kind, image, client = rows[version]
    assert kind == "v0.33.0"
    assert image == f"kindest/node:v{version}@sha256:{digest}"
    assert client == "v1.36.8"
    assert abs(int(client.split(".")[1]) - int(version.split(".")[1])) <= 1

    target = Target("qual-446", "default", tmp_path, PROFILE, 18443)
    baseline = operations.load_profile(name=PROFILE)
    candidate = baseline | {"kindVersion": kind, "nodeImage": image}
    expected = operations.configuration(target)
    assert [node["role"] for node in expected["nodes"]] == ["control-plane", "worker"]
    assert expected["networking"] == {
        "apiServerAddress": "127.0.0.1",
        "disableDefaultCNI": True,
        "kubeProxyMode": "none",
    }
    assert expected["nodes"][1]["extraPortMappings"][0]["listenAddress"] == "127.0.0.1"
    for node in expected["nodes"]:
        node["image"] = image
    assert operations.render(target, candidate) == expected
    assert candidate["minimumEngine"] == {"cpus": 4, "memoryBytes": 12 * 1024**3}
    assert operations.scheduler_envelopes(target) == {
        role: {"cpuMillicores": 1750, "memoryBytes": 3484 * 1024**2}
        for role in ("control-plane", "worker")
    }

    path = tmp_path / "candidate.yaml"
    path.write_text(yaml.safe_dump(candidate))
    with pytest.raises(ValueError, match="differs from reviewed"):
        operations.load_profile(path, name=PROFILE)

    def command(_: Target, argv: list[str]) -> str:
        assert argv == ["kind", "version"]
        return f"kind {kind} go1.26.7 linux/amd64"

    with pytest.raises(ValueError, match="reviewed kind version"):
        replace(runtime, command=command).prerequisites(target, creating=True)
    data = ready(target)
    runtime.check_readiness(target, data)
    for item in data["items"]:
        item["status"]["nodeInfo"]["kubeletVersion"] = f"v{version}"
    with pytest.raises(ValueError, match="differs from pinned image"):
        runtime.check_readiness(target, data)


def test_new_kind_storage_cannot_inherit_the_old_projection() -> None:
    release = assets.selection()
    storage = release["assets"]["kind-storage"]
    assert storage["version"] == "0.31.0"
    storage.update(
        version="0.33.0",
        url=storage["url"].replace("/v0.31.0/", "/v0.33.0/"),
        sha256="a50b6d4360d96d90005e8ea76f0d5c5171fd51c1c33ecc7a8049dfa32f3d6803",
    )
    with pytest.raises(ValueError, match="Unreviewed kind storage"):
        assets.download(release=release, quiet=True)
