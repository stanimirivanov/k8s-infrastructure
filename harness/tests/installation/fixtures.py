import json
import shutil
from pathlib import Path

from tests.fixtures import asset_http

from .environment import ROOT


def stage_asset_cases(directory: Path) -> None:
    """Prepare the legacy fixture inputs for a caller with only the wheel installed."""
    from scripts.capabilities.argo_workflows import cli as workflows
    from scripts.capabilities.database import assets as database
    from scripts.capabilities.delegated_argo import config as argo
    from scripts.capabilities.network import assets as network
    from tests.fixtures.delegated_argo import fixture_assets

    net = network.selection()
    db = database.selection()
    delegated = argo.selection()
    selected = workflows.load_selection()
    _, chart, crds = asset_http.stage_network(directory, net, network.GATEWAY_CRDS)
    _, documents = asset_http.stage_database(directory, db)
    resources = asset_http.workflow_resources(workflows.CRDS)
    manifest = "\n---\n".join(map(json.dumps, resources)).encode()
    (directory / "workflows.yaml").write_bytes(manifest)
    asset_http.stage(directory, selected, manifest)
    expected = {}
    for name, asset in delegated.items():
        # Both routes can pin the same Workflows URL.
        if asset["url"] == selected["url"]:
            expected[name] = resources
            asset_http.stage(directory, asset, manifest)
        else:
            document = {"kind": "ConfigMap", "name": name}
            expected[name] = [document]
            asset_http.stage(directory, asset, json.dumps(document).encode())
    invalid = {"url": "https://raw.githubusercontent.com/example/repo/v1/empty.yaml"}
    asset_http.stage(directory, invalid, b"---")
    cases = {
        "shared": fixture_assets()["argocd-apis"],
        "invalidDatabase": invalid,
        "inputs": [net, db, delegated, selected],
        "expected": [chart.hex(), crds, documents],
        "argo": expected,
    }
    (directory / "assets.json").write_text(json.dumps(cases), encoding="utf-8")


def stage_checkout(reviewed: Path) -> None:
    for name in (
        "isolated-local/profile.yaml",
        "isolated-argo-local/profile.yaml",
        "isolated-network-local/profile.yaml",
        "isolated-network-full-local/profile.yaml",
        "isolated-network-transition-test-local/profile.yaml",
        "minimal-demo/profile.yaml",
        "minimal-demo/staging-images.yaml",
        "isolated-network-local/cilium-values.yaml",
        "isolated-network-local/releases.json",
        "kind-perfeng-checkout/database.json",
        "isolated-network-local/database/releases.json",
        "isolated-local/addons/argo/releases.json",
        "iac-pilot/rehearsal/probes.yaml",
        "iac-pilot/main.tf",
        "iac-pilot/.terraform.lock.hcl",
        "perfeng-local/cluster-config.yaml",
        "perfeng-local/addons/argocd/kustomization.yaml",
        "perfeng-local/addons/argocd/namespace.yaml",
        "perfeng-local/addons/argocd/redis-pull-policy.yaml",
        "perfeng-local/addons/argo-workflows/release.json",
        "perfeng-local/addons/argo-workflows/namespace.yaml",
    ):
        path = Path("clusters/local-kind") / name
        (reviewed / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, reviewed / path)
    for name in (
        "fixtures/asset_http.py",
        "fixtures/network_chart.py",
        "fixtures/minimal_network.py",
        "fixtures/argo-workflows.yaml",
        "test_perfeng_discovery.py",
        "test_iac_pilot.py",
        "test_argocd_diagnostics.py",
        "test_audit_witness.py",
        "test_registered_audit.py",
        "test_registered_qualification.py",
        "test_bounded_bootstrap.py",
        "test_minimal_preparation.py",
        "test_minimal_bootstrap.py",
        "test_minimal_staging.py",
        "test_resource_peaks.py",
        "test_isolated_provider.py",
        "test_consumer_kind.py",
        "test_isolated_removal.py",
        "test_bounded_creation.py",
        "test_host_policy.py",
        "test_host_admission.py",
        "test_host_observer.py",
        "test_workflows.py",
        "test_workflows_provider.py",
        "test_resource_metrics.py",
        "test_metrics_provider.py",
        "test_argocd_provider.py",
        "test_argocd.py",
        "test_argocd_status.py",
        "test_asset_downloads.py",
        "fixtures/argo-argocd.yaml",
        "fixtures/delegated_argo.py",
        "fixtures/host_admission.py",
        "test_delegated_authority.py",
        "test_delegated_probes.py",
        "fixtures/argo_cycle.py",
        "test_minimal_argo_cycle.py",
        "test_minimal_argo_worker.py",
        "test_minimal_argo.py",
        "test_minimal_argo_assets.py",
        "test_minimal_argo_evidence.py",
        "test_minimal_argo_recovery.py",
        "fixtures/database-controllers.yaml",
        "test_database_provider.py",
        "test_database_controllers.py",
        "test_database_admission.py",
        "fixtures/database_rollout.py",
        "test_registered_database.py",
        "test_configuration.py",
        "test_profile_transition.py",
        "test_profile_transition_shell.py",
        "test_transition_drill.py",
        "test_minimal_profile.py",
        "test_node_capacity.py",
        "test_capacity_qualification.py",
        "test_database_persistence.py",
        "test_database_entrypoints.py",
        "test_network_operations.py",
        "test_network_render.py",
        "test_minimal_network_run.py",
        "test_network_entrypoints.py",
    ):
        path = Path("tests") / name
        (reviewed / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, reviewed / path)
    shutil.copyfile(ROOT / "uv.lock", reviewed / "uv.lock")
