"""Sample only the lifetime-bound nodes of one admitted disposable attempt."""

import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import resource_peaks
from scripts.providers.local_kind.minimal_demo import bootstrap
from src.k8s_infrastructure_provider import runtime
from src.k8s_infrastructure_provider.host_admission import compat as admission
from src.k8s_infrastructure_provider.resource_peaks import Sampler, compat
from tests import test_minimal_staging as staging

HOST = admission.observation
REF = "b" * 64


def cgroup(path):
    path.mkdir(parents=True)
    (path / "memory.current").write_text("20")
    (path / "memory.peak").write_text("50")
    (path / "cpu.stat").write_text("usage_usec 5\nnr_periods 3\nnr_throttled 2\nthrottled_usec 1\n")
    (path / "cgroup.events").write_text("populated 1")
    return resource_peaks.read_cgroup(path)["cgroupIdentity"]


@pytest.fixture
def case(monkeypatch):
    prepared = staging.ReviewedImageStagingTests()
    prepared.setUp()
    try:
        prepared.prepare_attempt()
        fixture = SimpleNamespace(**vars(prepared))
        target = fixture.target
        provider = bootstrap.operations
        fixture.sampler = Sampler(provider)
        fixture.paths = {name: fixture.root / name for name in fixture.kernel}
        for name, path in fixture.paths.items():
            fixture.kernel[name]["cgroupIdentity"] = cgroup(path)
        fixture.worker = f"{target.name}-worker"
        fixture.scope = (
            fixture.paths[fixture.worker] / "kubepods.slice" / f"cri-containerd-{REF}.scope"
        )
        cgroup(fixture.scope)
        cgroup(
            fixture.root / "foreign-worker" / "kubepods.slice" / f"cri-containerd-{'f' * 64}.scope"
        )
        receipt = bootstrap.artifact_path(target, "bootstrap.json")
        fixture.cold = json.loads(receipt.read_bytes())
        fixture.cold.update(
            kernelEvidence=fixture.kernel,
            nodeImage=staging.load_profile(name=target.profile)["nodeImage"],
        )
        prepared.write(receipt, fixture.cold)
        monkeypatch.setattr(provider, "source_digest", lambda: staging.ARTIFACT)
        monkeypatch.setattr(
            provider, "node_observations", lambda *_: (fixture.kernel, fixture.paths)
        )
        monkeypatch.setattr(provider, "physical_engine", lambda *_: fixture.stores)
        monkeypatch.setattr(
            provider.lifecycle, "source_identity", lambda _: {"providerRevision": staging.REVISION}
        )
        fixture.live = provider.lifecycle.runtime
        monkeypatch.setattr(fixture.live, "prerequisites", lambda _: staging.ENDPOINT)
        monkeypatch.setattr(fixture.live, "clusters", lambda _: [target.name])
        monkeypatch.setattr(fixture.live, "node_identity", lambda _: fixture.kernel)
        monkeypatch.setattr(fixture.live, "verify_context", lambda _: fixture.kubeconfig)
        monkeypatch.setattr(HOST, "host_id", lambda: staging.BOOT)
        monkeypatch.setattr(HOST, "mem_available", lambda: 5 * admission.GIB)
        monkeypatch.setattr(HOST, "mount_records", lambda: [(fixture.root, "ext4")])
        monkeypatch.setattr(compat.native, "observe_tooling", lambda *_: {})
        fixture.pod = {
            "metadata": {"uid": staging.INCARNATION, "name": "pod", "namespace": "default"},
            "spec": {"nodeName": fixture.worker, "containers": [{"name": "app"}]},
            "status": {
                "containerStatuses": [
                    {
                        "name": "app",
                        "containerID": "containerd://" + REF,
                        "restartCount": 0,
                        "state": {"running": {"startedAt": "2026-01-01T00:00:00Z"}},
                    }
                ]
            },
        }

        def api(args, cwd, **options):
            assert target.context in args
            if args[-1] == "/api/v1/namespaces/kube-system":
                return json.dumps({"metadata": {"uid": staging.INCARNATION}}).encode()
            assert args[-1] == "/api/v1/pods?limit=256"
            return json.dumps({"items": [fixture.pod]}).encode()

        monkeypatch.setattr(runtime, "checked_output", api)
        yield fixture
    finally:
        prepared.doCleanups()


def bind(case):
    return case.sampler.bind(case.target, case.request, staging.BOOT)


def sample(case, bound):
    return case.sampler.sample(case.target, case.request, bound, lambda: 0, time.time_ns(), 3)


def test_two_original_nodes_one_physical_store_and_no_foreign_scopes(case, monkeypatch):
    bound = bind(case)
    assert case.kubeconfig not in repr(bound)
    reads = []
    original = compat.native.container_scopes

    def scan(root):
        reads.append(root.resolve())
        return original(root)

    monkeypatch.setattr(compat.native, "container_scopes", scan)
    frame = sample(case, bound)
    assert set(reads) == set(case.paths.values())
    assert set(frame["nodes"]) == set(case.owner["nodeIds"])
    assert list(frame["filesystems"]) == [case.filesystem_id]
    assert frame["containers"][0]["counterState"] == "observed"
    assert frame["host"]["memAvailableBytes"] == 5 * admission.GIB
    assert not frame["unattributedRuntimeScopes"]


def test_replaced_node_with_missing_files_cannot_redirect_scope_scan(case, monkeypatch):
    bound = bind(case)
    node = case.paths[case.worker]
    node.rename(node.with_suffix(".old"))
    node.mkdir()
    scan = Mock(wraps=compat.native.container_scopes)
    monkeypatch.setattr(compat.native, "container_scopes", scan)
    with pytest.raises(runtime.IdentityMismatch):
        sample(case, bound)
    scan.assert_not_called()


@pytest.mark.parametrize("change", ["startedAt", "id", "cgroupIdentity"])
def test_restart_or_replacement_refused_before_sampling(case, change):
    case.kernel[case.worker][change] = "changed"
    with pytest.raises(runtime.IdentityMismatch):
        bind(case)


@pytest.mark.parametrize(
    "change", ["host", "owner", "incarnation", "foreign-pod", "future", "disk"]
)
def test_lost_binding_invalidates_frame(case, monkeypatch, change):
    bound = bind(case)
    if change == "host":
        monkeypatch.setattr(HOST, "host_id", lambda: "reboot")
    elif change == "owner":
        bound.owner["nonce"] = "new"
    elif change == "incarnation":
        monkeypatch.setattr(
            runtime, "checked_output", lambda *a, **kw: b'{"metadata":{"uid":"other"}}'
        )
    elif change == "foreign-pod":
        case.pod["spec"]["nodeName"] = "foreign-worker"
    elif change == "future":
        case.pod["status"]["containerStatuses"][0]["state"]["running"]["startedAt"] = (
            "2111-01-01T00:00:00Z"
        )
    else:
        bound.stores.clear()
    with pytest.raises(ValueError):
        sample(case, bound)


@pytest.mark.parametrize("missing", ["node", "counter", "scope", "status"])
def test_missing_counter_preserves_other_accounts(case, missing):
    bound = bind(case)
    if missing == "node":
        (case.paths[case.worker] / "memory.peak").unlink()
    elif missing == "counter":
        (case.scope / "cpu.stat").unlink()
    elif missing == "scope":
        case.scope.rename(case.scope.with_suffix(".removed"))
    else:
        case.pod.pop("status")
    frame = sample(case, bound)
    if missing == "node":
        assert frame["nodes"][case.worker] is None
        assert frame["containers"][0]["counterState"] == "observed"
    else:
        assert frame["containers"][0]["counters"] is None
        assert frame["nodes"][case.worker]["lifetimeMemoryPeakBytes"] == 50
    assert bool(frame["unattributedRuntimeScopes"]) == (missing == "status")


@pytest.mark.parametrize(
    "change", ["context", "endpoint", "paths", "journal", "filesystem", "owner"]
)
def test_refuse_drift_during_binding(case, change, monkeypatch):
    if change == "context":
        monkeypatch.setattr(case.live, "verify_context", Mock(side_effect=ValueError("private")))
    elif change == "endpoint":
        monkeypatch.setattr(case.live, "prerequisites", lambda _: "different")
    elif change == "paths":
        case.paths["extra"] = case.root
    elif change == "owner":
        case.target.path("owner.json").write_text("{}")
    else:
        if change == "journal":
            case.cold["nodes"] = []
        else:
            case.cold["admission"]["filesystems"] = []
        bootstrap.artifact_path(case.target, "bootstrap.json").write_text(json.dumps(case.cold))
    with pytest.raises(runtime.IdentityMismatch):
        bind(case)


def test_lifetime_changes_under_open_descriptor_cannot_follow_new_path(case, monkeypatch):
    bound = bind(case)
    original = compat.native.container_scopes
    worker = case.paths[case.worker]

    def swap(path):
        if path.resolve() == worker:
            worker.rename(worker.with_suffix(".old"))
            worker.symlink_to(case.root / "foreign-worker", target_is_directory=True)
            assert set(original(path)) == {REF}
        return original(path)

    monkeypatch.setattr(compat.native, "container_scopes", swap)
    with pytest.raises(runtime.IdentityMismatch):
        sample(case, bound)
