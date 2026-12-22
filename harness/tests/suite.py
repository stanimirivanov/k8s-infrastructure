"""Load provider tests, harness tests, and docstring examples."""

from doctest import DocTestSuite
from pathlib import Path
from unittest import TestLoader, TestSuite

from harness import check_docs


def load_tests(loader: TestLoader, tests: TestSuite, pattern: str | None) -> TestSuite:
    """Combine native test discovery and explicit doctests.

    Keep provider test imports relative to their test directory and
    qualify harness test imports from the checkout root.
    """
    root = Path(__file__).resolve().parents[2]
    provider_tests = str(root / "tests")
    harness_tests = str(root / "harness" / "tests")
    pattern = pattern or "test*.py"
    tests.addTests(loader.discover(provider_tests, pattern, top_level_dir=provider_tests))
    tests.addTests(loader.discover(harness_tests, pattern, top_level_dir=str(root)))
    tests.addTests(DocTestSuite(check_docs))
    return tests


# Keep unittest-only consumers independent of pytest. Mixed legacy modules
# run in the integration lane if any case needs a socket or local program.
_INTEGRATION = frozenset(
    """
    test_resource_peaks test_asset_evidence test_minimal_argo_assets
    test_argo_overlays test_argocd test_asset_downloads test_asset_worker_input
    test_bounded_bootstrap test_checkout_metadata_audit test_consumer_kind
    test_database test_database_provider test_database_controllers test_registered_database test_database_documents test_database_entrypoints test_database_overlays
    test_delegated_argo test_delegated_authority test_delegation_refresh test_host_admission test_host_observer test_kind_baseline_argocd
    test_kind_just test_kind_just_bootstrap test_kind_just_create test_kind_just_destroy test_kind_just_registry test_kind_just_routes test_kind_just_baseline_qualification test_kind_just_declaration_preflight
    test_kind_just_declarations test_kind_just_plan_contract test_kind_storage
    test_kubeadm_reservations test_kubernetes test_local_kind test_perfeng_discovery test_minimal_argo_cycle test_minimal_argo_worker test_minimal_bootstrap
    test_minimal_database test_minimal_delegation test_minimal_delegation_storage
    test_minimal_network test_minimal_network_run test_minimal_preparation test_minimal_staging test_network
    test_neutral_restore test_network_entrypoints test_network_pins test_network_render test_network_tls test_node_capacity
    test_process_tree test_provider_helpers test_profile_transition_shell test_publisher test_resource_metrics
    test_runtime_diagnostics test_workflows test_workflows_provider
    test_cli test_cluster_tree test_current_guidance test_doctor test_hooks test_hosted_fixtures
    test_adapter_report test_inventory test_package_quality test_provider_independence test_repository_policy
    test_adapter_contracts test_stages
""".split()
)


def pytest_collection_modifyitems(items: list) -> None:
    """Classify existing fixture modules without changing native discovery."""
    for item in items:
        if item.path.stem in _INTEGRATION:
            item.add_marker("integration")
        if item.get_closest_marker("integration") is None:
            item.add_marker("disable_socket")


def pytest_addoption(parser) -> None:
    group = parser.getgroup("offline units")
    group.addoption("--unit-feedback", action="store_true", help="Record one local unit run")
    group.addoption("--unit-order-seed", type=int, help="Shuffle one unit run with this seed")


def pytest_configure(config) -> None:
    """Load feedback only for the serial, network-disabled pytest selection."""
    seed = config.getoption("unit_order_seed")
    if not config.getoption("unit_feedback") and seed is None:
        return

    import pytest

    from harness.tests.feedback import UnitFeedback

    overrides = ("--force-enable-socket", "--allow-hosts", "--allow-unix-socket", "numprocesses")
    if not config.getoption("--disable-socket") or any(
        config.getoption(flag, None) for flag in overrides
    ):
        raise pytest.UsageError("Unit feedback requires --disable-socket and serial execution")
    if not config.option.collectonly:
        config.pluginmanager.register(UnitFeedback(config.rootpath, seed))
