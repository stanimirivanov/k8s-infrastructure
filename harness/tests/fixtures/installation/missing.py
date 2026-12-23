if __name__ == "__main__":
    import sys

    from k8s_infrastructure_provider.assets import fetch_assets

    assert fetch_assets([], limit=24) == []
    sys.path.insert(0, sys.argv[1])
    from importlib import import_module

    modules = (
        "scripts.capabilities.network.runtime",
        "scripts.capabilities.delegated_argo.qualification",
    )
    if ".transition." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.transition")
        import_module("k8s_infrastructure_qualification.transition")
        modules = (
            ("scripts.consumer_transition_drill",)
            if "qualification" in sys.argv[2]
            else ("scripts.consumer_transition",)
        )
    if ".capacity." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.capacity")
        import_module("k8s_infrastructure_qualification.capacity")
        modules = (
            ("scripts.capacity_qualification",)
            if "qualification" in sys.argv[2]
            else ("scripts.consumer_capacity",)
        )
    if ".configuration." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.configuration")
        modules = ("scripts.configuration_check",)
    if sys.argv[2].endswith("._jobs"):
        assert callable(import_module("k8s_infrastructure_qualification").assert_job_completed)
        modules = ("scripts.providers.local_kind.registered_qualification",)
    if ".delegated_argo." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.delegated_argo")
        import_module("k8s_infrastructure_qualification.delegated_argo")
        modules = ("scripts.delegated_argo",)
    if ".argo_cycle." in sys.argv[2]:
        import_module("k8s_infrastructure_qualification.argo_cycle")
        modules = ("scripts.providers.local_kind.minimal_demo.argo.cycle",)
    if ".minimal_argo." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.minimal_argo")
        import_module("k8s_infrastructure_qualification.minimal_argo")
        modules = ("scripts.minimal_argo",)
    if ".database." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.database")
        import_module("k8s_infrastructure_qualification.database")
        modules = (
            ("scripts.providers.local_kind.registered_database",)
            if sys.argv[2].endswith("._checkout")
            else ("scripts.database",)
        )
    if ".minimal_database." in sys.argv[2] or sys.argv[2].endswith(".database._admission"):
        import_module("k8s_infrastructure_provider.minimal_database")
        import_module("k8s_infrastructure_qualification.database")
        modules = ("scripts.minimal_database",)
    if ".network." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.network")
        import_module("k8s_infrastructure_qualification.network")
        modules = ("scripts.network",)
    if ".minimal_network." in sys.argv[2] or sys.argv[2].endswith(".network._minimal"):
        import_module("k8s_infrastructure_provider.minimal_network")
        import_module("k8s_infrastructure_qualification.network")
        modules = ("scripts.minimal_network",)
    if ".isolated." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.isolated")
        modules = ("scripts.consumer_kind",)
    if ".resource_peaks." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.resource_peaks")
        modules = ("scripts.resource_peaks", "scripts.peak_observation")
    if ".image_staging." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.image_staging")
        modules = (
            "scripts.providers.local_kind.minimal_demo.image_staging",
            "scripts.providers.local_kind.minimal_demo.image_catalog",
        )
    if ".cold_start." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.cold_start")
        modules = ("scripts.minimal_bootstrap", "scripts.bounded_docker")
    if ".bounded_docker." in sys.argv[2]:
        import_module("k8s_infrastructure_provider.bounded_docker")
        modules = ("scripts.bounded_docker",)
    if ".registered_audit." in sys.argv[2]:
        import_module("k8s_infrastructure_qualification.registered_audit")
        modules = ("scripts.providers.local_kind.registered_audit",)
    if ".rollout." in sys.argv[2]:
        modules = ("scripts.argocd", "scripts.argocd_status")
    if ".perfeng." in sys.argv[2] or sys.argv[2].endswith("._runner"):
        modules = ("scripts.providers.local_kind.perfeng",)
    if ".cli._options" in sys.argv[2]:
        import_module("k8s_infrastructure_provider.cli")
        modules = ("scripts.minimal_delegation", "scripts.host_admission_cli", "scripts.iac_pilot")
    if ".host_admission." in sys.argv[2]:
        modules = (
            "scripts.host_admission",
            "scripts.host_admission_cli",
            "scripts.host_observation",
        )
    if sys.argv[2].endswith("._processes"):
        modules += ("scripts.host_observation",)
    if ".argo_workflows." in sys.argv[2]:
        modules = ("scripts.workflows",)
    elif sys.argv[2].endswith(("._workflows", "._argo", "._transport")):
        modules += ("scripts.workflows",)
    if ".resource_metrics." in sys.argv[2]:
        modules = ("scripts.resource_metrics", "scripts.metrics_chart")
    if ".argo_cd." in sys.argv[2]:
        modules = ("scripts.argocd", "scripts.argocd_status")
    if ".pilot." in sys.argv[2]:
        modules = ("scripts.iac_pilot",)
    for module in modules:
        try:
            import_module(module)
        except ModuleNotFoundError as error:
            assert error.name == sys.argv[2], error
        except ImportError as error:
            # A missing package-relative "from . import _compat" reports its parent.
            parent, name = sys.argv[2].rsplit(".", 1)
            assert sys.argv[2] in {
                "src.k8s_infrastructure_qualification.argo_cycle._process",
                "src.k8s_infrastructure_provider.capacity._policy",
                "src.k8s_infrastructure_provider.isolated._compat",
                "src.k8s_infrastructure_provider.minimal_argo._compat",
                "src.k8s_infrastructure_provider.minimal_argo._fence",
                "src.k8s_infrastructure_provider.minimal_argo._inventory",
                "src.k8s_infrastructure_provider.minimal_argo._pods",
                "src.k8s_infrastructure_provider.minimal_argo._receipts",
                "src.k8s_infrastructure_provider.delegated_argo._compat",
                "src.k8s_infrastructure_provider.database._compat",
                "src.k8s_infrastructure_provider.minimal_database._controllers",
                "src.k8s_infrastructure_provider.minimal_database._resources",
                "src.k8s_infrastructure_qualification.database._admission",
                "src.k8s_infrastructure_provider.network._compat",
                "src.k8s_infrastructure_provider.minimal_network._compat",
                "src.k8s_infrastructure_provider.network._resources",
                "src.k8s_infrastructure_qualification.network._fixtures",
                "src.k8s_infrastructure_qualification.network._tls",
                "src.k8s_infrastructure_provider.resource_peaks._cli",
                "src.k8s_infrastructure_provider.resource_peaks._compat",
                "src.k8s_infrastructure_provider.resource_peaks._native",
                "src.k8s_infrastructure_provider.image_staging._attempt",
                "src.k8s_infrastructure_provider.cold_start._compat",
                "src.k8s_infrastructure_provider.cold_start._checks",
                "src.k8s_infrastructure_provider.cold_start._docker",
                "src.k8s_infrastructure_provider.cold_start._bootstrap",
                "src.k8s_infrastructure_provider.cold_start._preparation",
                "src.k8s_infrastructure_provider.bounded_docker._compat",
                "src.k8s_infrastructure_provider.resource_metrics._compat",
                "src.k8s_infrastructure_qualification.registered_audit._compat",
            } or (
                parent == "src.k8s_infrastructure_provider.host_admission"
                and name in {"_compat", "_policy", "_observation"}
            ), error
            assert error.name == parent and repr(name) in str(error), error
        else:
            raise AssertionError("Missing reviewed source was accepted")
