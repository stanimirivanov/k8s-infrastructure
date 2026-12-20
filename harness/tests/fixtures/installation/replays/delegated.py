if __name__ == "__main__":
    import sys
    import unittest
    from unittest.mock import patch

    from k8s_infrastructure_provider import delegated_argo as installed
    from k8s_infrastructure_provider import isolated
    from k8s_infrastructure_qualification import delegated_argo as qualification

    sys.path.insert(0, sys.argv.pop(1))
    from scripts import delegated_argo, delegated_argo_qualification, delegated_argo_runtime
    from tests import test_delegated_authority as authority
    from tests import test_delegated_probes as probes

    assert type(delegated_argo.main.__self__) is authority.provider.Command is not installed.Command
    assert (
        type(delegated_argo_runtime.operations)
        is authority.provider.Authority
        is not installed.Authority
    )
    assert (
        type(delegated_argo_qualification.operations)
        is probes.probes.Qualification
        is not qualification.Qualification
    )

    def exercise():
        suite = unittest.TestSuite(
            unittest.defaultTestLoader.loadTestsFromModule(module) for module in (authority, probes)
        )
        assert unittest.TextTestRunner().run(suite).wasSuccessful()

    exercise()
    with (
        patch.multiple(authority, provider=installed, Target=isolated.Target),
        patch.multiple(probes, provider=installed, probes=qualification),
    ):
        exercise()
