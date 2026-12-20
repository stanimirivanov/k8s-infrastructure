if __name__ == "__main__":
    import sys
    import unittest
    from pathlib import Path
    from unittest.mock import patch

    from k8s_infrastructure_provider import host_admission as installed

    root = Path(sys.argv.pop(1))
    sys.path.insert(0, str(root))
    from scripts import host_admission, host_admission_cli, host_observation
    from src.k8s_infrastructure_provider import host_admission as selected
    from tests import test_host_admission as legacy
    from tests import test_host_observer as observer
    from tests import test_host_policy as policy

    assert host_admission.evaluate is selected.evaluate is not installed.evaluate
    assert host_observation.host_id is selected.host_id is not installed.host_id
    assert host_admission_cli.main is selected.main is not installed.main
    assert installed.source_digest() == selected.source_digest()
    with (
        patch("platform.system", return_value="Linux"),
        patch.object(Path, "read_text", return_value="fixture"),
    ):
        assert installed.host_id() == selected.host_id() == host_admission.digest("fixture")

    class Policy(policy.PolicyTests):
        api = installed

    class Observer(observer.ObserverTests):
        api = installed

    class Linux(observer.LinuxTests):
        api = installed

    loader = unittest.defaultTestLoader
    tests = unittest.TestSuite(
        loader.loadTestsFromTestCase(case) for case in (Policy, Observer, Linux)
    )
    assert tests.countTestCases() > 0
    for module in (policy, observer, legacy):
        tests.addTests(loader.loadTestsFromModule(module))
    result = unittest.TextTestRunner().run(tests)
    assert result.wasSuccessful() and not result.skipped
