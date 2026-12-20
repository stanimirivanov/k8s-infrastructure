if __name__ == "__main__":
    import sys
    import unittest
    from pathlib import Path

    from k8s_infrastructure_provider import resource_metrics as installed

    root = Path(sys.argv.pop(1))
    sys.path.insert(0, str(root))
    from scripts import metrics_chart, resource_metrics
    from src.k8s_infrastructure_provider import resource_metrics as selected
    from tests import test_metrics_provider as suite
    from tests import test_resource_metrics as legacy

    assert type(resource_metrics.main.__self__) is selected.Metrics is not installed.Metrics
    assert metrics_chart.validate.func is selected.verify_chart is not installed.verify_chart
    assert installed.verify_chart(root) == metrics_chart.validate()

    class Installed(suite.MetricsTests):
        api = installed.Metrics

    tests = unittest.defaultTestLoader.loadTestsFromTestCase(Installed)
    assert tests.countTestCases() > 0
    for module in (suite, legacy):
        tests.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
    result = unittest.TextTestRunner().run(tests)
    assert result.wasSuccessful() and not result.skipped
