if __name__ == "__main__":
    import sys
    import unittest

    from k8s_infrastructure_provider import argo_cd

    sys.path.insert(0, sys.argv.pop(1))
    from tests import test_argocd_provider as suite

    class Installed(suite.ProviderTests):
        bootstrap_type = argo_cd.Bootstrap
        controller_type = argo_cd.Controllers

    tests = unittest.defaultTestLoader.loadTestsFromTestCase(Installed)
    assert tests.countTestCases() > 0
    tests.addTests(unittest.defaultTestLoader.loadTestsFromModule(suite))
    result = unittest.TextTestRunner().run(tests)
    assert result.wasSuccessful() and not result.skipped
