"""Check the module identity of retained provider imports."""

import unittest
from importlib import import_module


class ProviderImportCompatibilityTests(unittest.TestCase):
    def test_legacy_imports_share_the_canonical_module_state(self) -> None:
        for legacy, canonical in (
            ("bounded_docker", "providers.local_kind.minimal_demo.docker"),
            ("capacity_qualification", "providers.local_kind.capacity.qualification"),
            ("consumer_capacity", "providers.local_kind.capacity.cli"),
            ("consumer_kind", "providers.local_kind.cli"),
            ("consumer_lifecycle", "providers.local_kind.lifecycle"),
            ("consumer_profile", "providers.local_kind.profile"),
            ("consumer_runtime", "providers.local_kind.runtime"),
            ("consumer_state", "providers.local_kind.state"),
            ("consumer_transition", "providers.local_kind.transition.cli"),
            ("consumer_transition_drill", "providers.local_kind.transition.drill"),
            ("database", "capabilities.database.cli"),
            ("database_assets", "capabilities.database.assets"),
            ("database_policy", "capabilities.database.policy"),
            ("database_qualification", "capabilities.database.qualification"),
            ("database_runtime", "capabilities.database.runtime"),
            ("delegated_argo", "capabilities.delegated_argo.cli"),
            ("delegated_argo_config", "capabilities.delegated_argo.config"),
            ("delegated_argo_policy", "capabilities.delegated_argo.policy"),
            ("delegated_argo_qualification", "capabilities.delegated_argo.qualification"),
            ("delegated_argo_render", "capabilities.delegated_argo.render"),
            ("delegated_argo_runtime", "capabilities.delegated_argo.runtime"),
            ("delegated_argo_schema", "capabilities.delegated_argo.schema"),
            ("host_admission", "capabilities.host_admission.policy"),
            ("host_admission_cli", "capabilities.host_admission.cli"),
            ("host_observation", "capabilities.host_admission.observation"),
            ("iac_pilot", "providers.local_kind.iac_pilot.cli"),
            ("iac_pilot_runtime", "providers.local_kind.iac_pilot.runtime"),
            ("iac_pilot_state", "providers.local_kind.iac_pilot.state"),
            ("kubelet_serving", "capabilities.resource_metrics.serving"),
            ("metrics_certificates", "capabilities.resource_metrics.certificates"),
            ("metrics_chart", "capabilities.resource_metrics.chart"),
            ("minimal_argo", "providers.local_kind.minimal_demo.argo.cli"),
            ("minimal_argo_assets", "providers.local_kind.minimal_demo.argo.assets"),
            ("minimal_argo_fence", "providers.local_kind.minimal_demo.argo.fence"),
            ("minimal_argo_qualification", "providers.local_kind.minimal_demo.argo.qualification"),
            ("minimal_bootstrap", "providers.local_kind.minimal_demo.bootstrap"),
            ("minimal_database", "providers.local_kind.minimal_demo.database.qualification"),
            ("minimal_database_ca", "providers.local_kind.minimal_demo.database.ca"),
            ("minimal_database_probes", "providers.local_kind.minimal_demo.database.probes"),
            ("minimal_database_resources", "providers.local_kind.minimal_demo.database.resources"),
            ("minimal_delegation", "providers.local_kind.minimal_demo.delegation.cli"),
            ("minimal_delegation_policy", "providers.local_kind.minimal_demo.delegation.policy"),
            ("minimal_delegation_probe", "providers.local_kind.minimal_demo.delegation.probe"),
            ("minimal_delegation_storage", "providers.local_kind.minimal_demo.delegation.storage"),
            (
                "minimal_delegation_storage_worker",
                "providers.local_kind.minimal_demo.delegation.storage_worker",
            ),
            ("minimal_foundation", "providers.local_kind.minimal_demo.foundation"),
            ("minimal_network", "providers.local_kind.minimal_demo.network"),
            ("network", "capabilities.network.cli"),
            ("network_assets", "capabilities.network.assets"),
            ("network_fixtures", "capabilities.network.fixtures"),
            ("network_qualification", "capabilities.network.qualification"),
            ("network_resources", "capabilities.network.resources"),
            ("network_runtime", "capabilities.network.runtime"),
            ("network_tls", "capabilities.network.tls"),
            ("node_capacity", "providers.local_kind.capacity.policy"),
            ("peak_observation", "providers.local_kind.minimal_demo.peak_observation"),
            ("profile_transition_model", "providers.local_kind.transition.model"),
            ("profile_transition_private", "providers.local_kind.transition.private"),
            ("profile_transition_runtime", "providers.local_kind.transition.runtime"),
            ("profile_transition_state", "providers.local_kind.transition.state"),
            ("resource_metrics", "capabilities.resource_metrics.cli"),
            ("resource_peaks", "providers.local_kind.minimal_demo.resource_peaks"),
        ):
            with self.subTest(legacy=legacy):
                self.assertIs(
                    import_module(f"scripts.{legacy}"), import_module(f"scripts.{canonical}")
                )
