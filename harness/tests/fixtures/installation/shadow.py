if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path

    from k8s_infrastructure_provider import assets as installed

    checkout = Path(sys.argv[1])
    sys.path.insert(0, str(checkout))
    from k8s_infrastructure_provider import LocalKind, argo_cd, rollout
    from k8s_infrastructure_provider import runtime as other_runtime
    from k8s_infrastructure_provider.perfeng import Lifecycle
    from scripts import argocd, argocd_status, bootstrap_failure, local_kind, process_tree
    from scripts.kube import objects, quantities
    from scripts.providers.local_kind import perfeng
    from src.k8s_infrastructure_provider import argo_cd as selected
    from src.k8s_infrastructure_provider import assets as legacy
    from src.k8s_infrastructure_provider import quantity, runtime

    assert type(argocd.execute.__self__) is selected.Bootstrap is not argo_cd.Bootstrap
    assert (
        type(argocd_status.wait_for_argocd.__self__)
        is selected.Controllers
        is not argo_cd.Controllers
    )
    assert argocd_status.workload_summary is not rollout.workload_summary
    assert (
        Path(argocd_status.workload_summary.__code__.co_filename)
        == checkout / "src/k8s_infrastructure_provider/rollout/_summary.py"
    )
    assert perfeng.LocalKind is not LocalKind
    assert (
        Path(perfeng.LocalKind.clusters.__code__.co_filename)
        == checkout / "src/k8s_infrastructure_provider/_local_kind.py"
    )
    from k8s_infrastructure_provider import pilot as installed_pilot
    from scripts import iac_pilot, iac_pilot_runtime, iac_pilot_state
    from src.k8s_infrastructure_provider import pilot as reviewed_pilot

    assert iac_pilot.pilot.main is reviewed_pilot.main is not installed_pilot.main
    assert iac_pilot_runtime.Runtime.inspect is reviewed_pilot.compat.Runtime.inspect
    assert iac_pilot_state.Target is reviewed_pilot.compat.Target
    assert (
        Path(iac_pilot.pilot.main.__code__.co_filename)
        == checkout / "src/k8s_infrastructure_provider/pilot/_lifecycle.py"
    )
    assert perfeng.Lifecycle is not Lifecycle
    assert (
        Path(perfeng.execute.__func__.__code__.co_filename)
        == checkout / "src/k8s_infrastructure_provider/perfeng/_lifecycle.py"
    )
    assert (
        Path(perfeng.run.__call__.__code__.co_filename)
        == checkout / "src/k8s_infrastructure_provider/runtime/_runner.py"
    )
    assert quantity is quantities.quantity
    assert local_kind.CommandFailure is runtime.CommandFailure is bootstrap_failure.CommandFailure
    assert runtime.CommandFailure is not other_runtime.CommandFailure
    assert process_tree.terminate is runtime.terminate
    from k8s_infrastructure_provider import contains as installed_contains
    from k8s_infrastructure_provider.sources import archive_errors, source_paths
    from k8s_infrastructure_qualification import assert_job_completed as installed_assertion
    from src.k8s_infrastructure_qualification import assert_job_completed as reviewed_assertion

    assert reviewed_assertion is not installed_assertion
    assert (
        Path(reviewed_assertion.__code__.co_filename)
        == checkout / "src/k8s_infrastructure_qualification/_jobs.py"
    )
    assert Path("src/k8s_infrastructure_provider/_objects.py") in set(source_paths(checkout))
    assert archive_errors(checkout, b"")

    assert objects.contains is not installed_contains
    assert (
        Path(objects.contains.__code__.co_filename)
        == checkout / "src/k8s_infrastructure_provider/_objects.py"
    )
    assert objects.contains({"x": 1}, {"x": 1, "y": 2})
    from scripts.capabilities.network import assets

    assert Path(installed.fetch_assets.__code__.co_filename).is_relative_to(Path(sys.argv[2]))
    assert Path(legacy.fetch_assets.__code__.co_filename) == (
        checkout / "src/k8s_infrastructure_provider/assets/_transport.py"
    )
    assert legacy.fetch_assets([], limit=24) == [b"reviewed revision"]
    assert installed.fetch_assets([], limit=24) == []
    assert assets.network_assets is legacy.network_assets
    assert assets.compat is legacy.compat
    assert assets.compat is not installed.compat
    assert assets.validate_network_pins is legacy.validate_network_pins
    assert assets.validate_network_pins is not installed.validate_network_pins
    from unittest.mock import patch

    from k8s_infrastructure_provider import Readiness as installed_readiness
    from scripts import delegated_argo_qualification, network_runtime
    from scripts.capabilities.delegated_argo import qualification
    from scripts.capabilities.delegated_argo.config import Delegation
    from scripts.capabilities.network import runtime as network
    from scripts.providers.local_kind import runtime
    from scripts.providers.local_kind.profile import Target

    assert delegated_argo_qualification is qualification
    assert network_runtime is network
    assert qualification.Readiness is network.Readiness
    assert qualification.Readiness is not installed_readiness
    assert Path(network.Readiness.workflow.__code__.co_filename) == (
        checkout / "src/k8s_infrastructure_provider/_readiness.py"
    )
    target = Target("sample", "local-engine", Path.cwd(), "isolated-argo-local")
    delegation = Delegation("sample", ("sample-apps",), (qualification.FIXTURE,))
    with patch.object(runtime, "run", side_effect=["uid||Succeeded", "uid||Error", ""]) as run:
        qualification.wait_workflow(target, delegation)
        try:
            qualification.wait_workflow(target, delegation)
        except ValueError as exc:
            assert "Error" in str(exc)
        else:
            raise AssertionError("Reviewed readiness accepted terminal failure")
        network.wait_controller(target, {"kind": "Deployment", "metadata": {"name": "operator"}})
        assert run.call_args.args[0][-4:] == [
            "rollout",
            "status",
            "deployment/operator",
            "--timeout=300s",
        ]

    release = json.loads(Path("database.json").read_text())
    pin = {"kind-storage": release["assets"]["kind-storage"]}
    cnpg = release["assets"]["cnpg"]
    assert legacy.verify_publisher_pin(cnpg) == installed.verify_publisher_pin(cnpg)
    proof = checkout / "src/k8s_infrastructure_provider/assets/cnpg-1.30.1.sig"
    proof.unlink()
    try:
        legacy.verify_publisher_pin(cnpg)
    except legacy.DownloadError as error:
        assert error.failure is legacy.Failure.SIGNATURE
    else:
        raise AssertionError("Installed proof masked missing reviewed signature")
    assert installed.verify_publisher_pin(cnpg) == "cloudnative-pg/cloudnative-pg"
    expected = installed.database_assets(pin, release["images"], quiet=True)
    assert legacy.database_assets(pin, release["images"], quiet=True) == expected
    import yaml

    groups = yaml.safe_load(Path("controllers.yaml").read_text())
    params = dict(release=release, consumer="probe", minimal=True)
    assert legacy.render_database(groups, **params) == installed.render_database(groups, **params)
    inputs = list(yaml.safe_load_all(Path("argo-workflows.yaml").read_text()))
    argo = dict(consumer="probe", namespace="probe-workflow-system", workflows=True, minimal=True)
    assert legacy.render_argo_controllers(inputs, **argo) == installed.render_argo_controllers(
        inputs, **argo
    )
    base = checkout / "src/k8s_infrastructure_provider/assets/argo/base/kustomization.yaml"
    reviewed = base.read_text()
    for old, changed in (
        ("metadata.namespace", "data.managed"),
        ("templateReferencing: Secure", "templateReferencing: Strict"),
    ):
        base.write_text(reviewed.replace(old, changed))
        try:
            legacy.render_argo_controllers(inputs, **argo)
        except ValueError as error:
            assert "Argo" in str(error)
        else:
            raise AssertionError("Changed subject or Workflow restrictions were accepted")
    base.write_text(reviewed)
    profile = checkout / "src/k8s_infrastructure_provider/assets/argo/minimal.yaml"
    profile.write_text(profile.read_text().replace("Recreate", "RollingUpdate"))
    for failure in (ValueError, FileNotFoundError):
        try:
            legacy.render_argo_controllers(inputs, **argo)
        except failure as error:
            if failure is ValueError:
                assert "Rendered Argo" in str(error)
        else:
            raise AssertionError("Installed Argo masked changed or absent staged data")
        profile.unlink(missing_ok=True)
    overlay = checkout / "src/k8s_infrastructure_provider/assets/database/minimal.yaml"
    original = overlay.read_text()
    for change in (
        original.replace("[base]", "[https://example.invalid/remote]"),
        original + "generators: [plugin.yaml]",
    ):
        overlay.write_text(change)
        try:
            legacy.render_database(groups, **params)
        except ValueError as error:
            assert "local input" in str(error)
        else:
            raise AssertionError("Unexpected Kustomize load path accepted")
    overlay.unlink()
    try:
        legacy.render_database(groups, **params)
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("Installed overlay masked missing staged data")
    resource = checkout / "src/k8s_infrastructure_provider/assets/kind-storage.yaml"
    resource.write_bytes(resource.read_bytes() + b"---\nkind: Deployment\n")
    for failure in (ValueError, FileNotFoundError):
        try:
            legacy.database_assets(pin, release["images"], quiet=True)
        except failure as error:
            if failure is ValueError:
                assert "SHA-256" in str(error)
        else:
            raise AssertionError("Installed data masked invalid reviewed storage")
        resource.unlink(missing_ok=True)
    assert installed.database_assets(pin, release["images"], quiet=True) == expected
