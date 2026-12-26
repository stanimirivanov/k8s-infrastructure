"""Measure disposable staging and reuse without live services."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from scripts.capabilities.database import assets as database
from scripts.capabilities.network import assets as network
from src.k8s_infrastructure_provider.__main__ import main
from tests.fixtures import asset_http
from tests.test_disposable_preflight import ROOT, select

pytestmark = pytest.mark.integration


@pytest.fixture
def releases(tmp_path, monkeypatch):
    from src.k8s_infrastructure_provider.isolated import _releases

    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    selection = select(state)
    folder = Path("clusters/local-kind/isolated-network-local")
    shutil.copytree(ROOT / folder, tmp_path / folder)
    net = network.selection()
    db = database.selection()
    asset_http.stage_network(tmp_path, net, network.GATEWAY_CRDS)
    asset_http.stage_database(tmp_path, db)
    for key, data in [("network", net), ("database", db)]:
        name, _ = _releases.INPUTS[key]
        path = tmp_path / folder / name
        path.write_text(json.dumps(data))
        monkeypatch.setitem(
            _releases.INPUTS, key, (name, hashlib.sha256(path.read_bytes()).hexdigest())
        )
    return ["disposable", "stage", str(selection), str(tmp_path), "--execute"]


def test_cold_and_warm_stage(releases, tmp_path, capsys):
    with asset_http.environment(tmp_path, mode="count"):
        assert main(releases) == 0
    sizes = [int(p.read_text()) for p in tmp_path.glob("transfer-*")]
    assert (len(sizes), sum(sizes)) == (27, 2768)
    cold = json.loads(capsys.readouterr().out)
    assert cold["transfers"] == 27 and cold["transferredBytes"] == 2768
    with asset_http.environment(tmp_path, mode="timeout"):
        assert main(releases) == 0
    warm = json.loads(capsys.readouterr().out)
    assert warm["transfers"] == warm["transferredBytes"] == 0
    assert not list(tmp_path.glob("started-*"))
    assert not (tmp_path / "state/.local").exists()


def exercise_services(root, monkeypatch):
    from dataclasses import replace
    from unittest.mock import Mock

    from scripts.capabilities.database.runtime import operations as db
    from scripts.capabilities.network.runtime import operations as cni
    from src.k8s_infrastructure_provider.isolated import Target

    target = Target("sandbox", "local-engine", root / "state", "isolated-network-local", 18443)
    lifecycle = Mock()
    lifecycle.creation_owner.return_value = {"phase": "provisioned"}
    net = replace(
        cni,
        assets=replace(
            cni.assets,
            root=root,
            release_file=lambda: root / "clusters/local-kind/isolated-network-local/releases.json",
        ),
        lifecycle=lifecycle,
    )
    store = replace(
        db,
        assets=replace(db.assets, root=root, release_file=None),
        lifecycle=lifecycle,
        network_health=net.health,
    )
    for name in ("require_fresh_cni", "install_apis", "apply_objects"):
        monkeypatch.setattr(type(net), name, Mock())
    for name in ("verify_driver", "install_rendered"):
        monkeypatch.setattr(type(store), name, Mock())
    network_observer, database_observer = Mock(), Mock()
    monkeypatch.setattr(type(net), "observe", network_observer)
    monkeypatch.setattr(type(store), "observe", database_observer)
    monkeypatch.setattr(type(net.assets), "render", Mock(return_value=([], [])))
    monkeypatch.setattr(type(store.assets), "render", Mock(return_value={}))
    net.install(target)
    net.health(target)
    store.install(target)
    store.health(target)
    net.health(target)
    store.health(target)
    assert lifecycle.health.call_count == 5
    assert network_observer.call_count == 4 and database_observer.call_count == 2


def test_unstaged_setup_and_repeated_health(releases, tmp_path, monkeypatch):
    with asset_http.environment(tmp_path, mode="count"):
        exercise_services(tmp_path, monkeypatch)
    sizes = [int(p.read_text()) for p in tmp_path.glob("transfer-*")]
    assert (len(sizes), sum(sizes)) == (105, 10849)


def test_setup_and_repeated_health_use_no_more_transfers(releases, tmp_path, monkeypatch):
    with asset_http.environment(tmp_path):
        assert main(releases) == 0
    with asset_http.environment(tmp_path, mode="timeout"):
        exercise_services(tmp_path, monkeypatch)
    assert not list(tmp_path.glob("started-*"))


def test_qualification_preview_discloses_remote_operator_reads(
    releases, tmp_path, monkeypatch, capsys
):
    from unittest.mock import Mock

    from src.k8s_infrastructure_provider import database as provider
    from src.k8s_infrastructure_provider.isolated import Target

    with asset_http.environment(tmp_path):
        assert main(releases) == 0
    capsys.readouterr()
    target = Target("sandbox", "local-engine", tmp_path / "state", "isolated-network-local", 18443)
    assert target.release_cache is not None
    assets = provider.Assets(tmp_path)
    desired = {
        "kind": "Deployment",
        "metadata": {
            "name": "cnpg-controller-manager",
            "namespace": "cnpg-system",
            "labels": assets.labels(target),
        },
        "spec": {"template": {"spec": {"containers": [{"name": "operator", "image": "fixture"}]}}},
    }
    actual = desired | {"metadata": desired["metadata"] | {"uid": "fixture-operator"}}
    kube = Mock(return_value=json.dumps({"items": [actual]}))
    operations = provider.Database(assets, Mock(), kube, Mock(), Mock(), Mock())
    cli = provider.Command(
        provider.Policy(operations), Mock(), Mock(), Mock(), Mock(), Mock(), Mock()
    )
    args = [
        "qualify",
        "--profile",
        target.profile,
        "--consumer",
        target.consumer,
        "--docker-context",
        target.docker_context,
        "--state-root",
        str(target.state_root),
        "--https-port",
        "18443",
    ]
    with asset_http.environment(tmp_path, mode="timeout"):
        assert cli.main(args) == 0
    preview = json.loads(capsys.readouterr().out)
    kube.assert_not_called()
    assert not list(tmp_path.glob("started-*"))
    monkeypatch.setattr(provider.Assets, "render", Mock(return_value={"cnpg": [desired]}))
    with asset_http.environment(tmp_path, mode="count"):
        assert operations.operator(target)[1]["metadata"]["uid"] == "fixture-operator"
    assert len(list(tmp_path.glob("transfer-*"))) == 3
    for field in ("mutations", "qualification"):
        assert all(
            term in preview[field]
            for term in ("HTTPS", "cert-manager", "CloudNativePG", "Barman", "even with staged")
        )


@pytest.mark.parametrize("damage", ["missing", "corrupt", "redirected"])
def test_damage_refuses_stage_and_preflight_without_fallback(
    releases, tmp_path, monkeypatch, capsys, damage
):
    from tests.test_disposable_preflight import laptop

    with asset_http.environment(tmp_path):
        assert main(releases) == 0
    capsys.readouterr()
    entries = tmp_path / "state/release-inputs/sha256"
    blob = next(entries.iterdir())
    if damage == "missing":
        blob.unlink()
    elif damage == "redirected":
        blob.rename(tmp_path / "outside")
        blob.symlink_to(tmp_path / "outside")
    else:
        blob.write_bytes(b"private-marker")
    with asset_http.environment(tmp_path, mode="timeout"):
        assert main(releases) == 1
        with pytest.raises(ValueError, match="staged inputs|SHA-256 mismatch"):
            exercise_services(tmp_path, monkeypatch)
    assert not list(tmp_path.glob("started-*"))
    assert "private-marker" not in capsys.readouterr().err
    laptop(monkeypatch, tmp_path)
    assert main(["disposable", "preflight", *releases[2:4]]) == 1
    assert "releaseInputs" in json.loads(capsys.readouterr().out)["blockers"]


def test_stage_requires_one_explicit_authorization_and_matching_files(releases, tmp_path):
    for args in (releases[:-1], [*releases, "--execute"], [*releases[:-1], "--exec"]):
        with pytest.raises(SystemExit) as error:
            main(args)
        assert error.value.code == 2
    (tmp_path / "clusters/local-kind/isolated-network-local/cilium-values.yaml").unlink()
    with asset_http.environment(tmp_path, mode="timeout"):
        assert main(releases) == 1
    assert not list(tmp_path.glob("started-*"))
    assert not (tmp_path / "state/release-inputs").exists()


def test_unavailable_upstream_stops_before_publication(releases, tmp_path, capsys):
    with asset_http.environment(tmp_path, mode="timeout"):
        assert main(releases) == 1
    error = capsys.readouterr().err
    assert "timed out" in error and "private upstream detail" not in error
    assert list(tmp_path.glob("started-*"))
    assert not list((tmp_path / "state/release-inputs").iterdir())


def test_interrupted_publication_never_exposes_partial_bytes(releases, tmp_path, monkeypatch):
    from src.k8s_infrastructure_provider import records

    destination = tmp_path / "state/release-inputs/sha256"
    original = records.create_private

    def interrupt(path, data):
        original(path, data)
        assert not destination.exists()
        raise KeyboardInterrupt

    with asset_http.environment(tmp_path), monkeypatch.context() as context:
        context.setattr(records, "create_private", interrupt)
        with pytest.raises(KeyboardInterrupt):
            main(releases)
    assert not destination.exists()
    with asset_http.environment(tmp_path):
        assert main(releases) == 0
    assert len(list(destination.iterdir())) == 27


def test_readers_and_publisher_refusal(releases, tmp_path, monkeypatch, capsys):
    from concurrent.futures import ThreadPoolExecutor

    from src.k8s_infrastructure_provider import records
    from src.k8s_infrastructure_provider.assets import _manifests

    with asset_http.environment(tmp_path):
        assert main(releases) == 0
    capsys.readouterr()
    store = records.ReleaseStore.selected(tmp_path / "state")
    assert store is not None
    digest = next(store.directory.iterdir()).name
    with ThreadPoolExecutor(max_workers=4) as readers:
        results = list(readers.map(lambda _: store.read(digest, store.network_limit), range(12)))
    assert all(hashlib.sha256(data).hexdigest() == digest for data in results)

    def rejected(pin):
        if "cloudnative-pg/cloudnative-pg" in pin["url"]:
            raise ValueError("private-marker")
        return None

    monkeypatch.setattr(_manifests, "verify_pin", rejected)
    with asset_http.environment(tmp_path, mode="timeout"):
        assert main(releases) == 1
        with pytest.raises(ValueError, match="publisher signature"):
            exercise_services(tmp_path, monkeypatch)
    assert not list(tmp_path.glob("started-*"))
    err = capsys.readouterr().err
    assert "publisher signature" in err and "private-marker" not in err
