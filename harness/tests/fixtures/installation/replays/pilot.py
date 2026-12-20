if __name__ == "__main__":
    import sys
    import unittest
    from pathlib import Path

    from k8s_infrastructure_provider import pilot

    root = Path(sys.argv.pop(1))
    sys.path.insert(0, str(root))
    from scripts import argocd, local_kind
    from tests import test_iac_pilot as suite

    def installed_main(argv: list[str] | None = None) -> int:
        return pilot.main(argv, provider=root, argo=argocd, runner=local_kind.run)

    class Installed(suite.PilotLifecycleTests):
        runtime_type = pilot.compat.Runtime
        entry = staticmethod(installed_main)

    # The staged launcher and installed API use the same historical plan and interruption cases.
    tests = unittest.defaultTestLoader.loadTestsFromModule(suite)
    installed = unittest.defaultTestLoader.loadTestsFromTestCase(Installed)
    assert installed.countTestCases() > 0
    tests.addTests(installed)
    result = unittest.TextTestRunner().run(tests)
    assert result.wasSuccessful() and not result.skipped
