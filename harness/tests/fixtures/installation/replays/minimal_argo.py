"""Run the same offline transitions with the pinned and installed Argo packages."""

if __name__ == "__main__":
    import sys
    import unittest
    from importlib import reload
    from unittest.mock import patch

    from k8s_infrastructure_provider import minimal_argo as installed
    from k8s_infrastructure_provider.runtime import CommandFailure
    from k8s_infrastructure_qualification import minimal_argo as evidence

    sys.path.insert(0, sys.argv.pop(1))
    from scripts import minimal_argo
    from scripts.providers.local_kind.minimal_demo.argo import assets, cli, fence, qualification
    from src import k8s_infrastructure_provider as provider
    from src import k8s_infrastructure_qualification as checks
    from src.k8s_infrastructure_provider import minimal_argo as pinned
    from src.k8s_infrastructure_qualification import minimal_argo as pinned_checks
    from tests import test_minimal_argo as lifecycle
    from tests import test_minimal_argo_assets as manifests

    def exercise(operations, producers):
        assert minimal_argo is cli
        assert type(cli.operations) is operations.Lifecycle
        assert type(cli.main.__self__) is operations.Command
        assert type(fence.operations) is operations.Fence
        assert type(cli.qualification) is producers.Qualification
        assert type(qualification.evidence) is producers.Evidence
        suite = unittest.TestSuite(
            unittest.defaultTestLoader.loadTestsFromModule(module)
            for module in (lifecycle, manifests)
        )
        assert unittest.TextTestRunner().run(suite).wasSuccessful()

    assert pinned.Lifecycle is not installed.Lifecycle
    assert pinned_checks.Qualification is not evidence.Qualification
    exercise(pinned, pinned_checks)
    with (
        patch.object(provider, "minimal_argo", installed),
        patch.object(checks, "minimal_argo", evidence),
        patch.object(manifests, "CommandFailure", CommandFailure),
    ):
        for adapter in (assets, fence, qualification, cli):
            reload(adapter)
        exercise(installed, evidence)
