"""Replay the reviewed checkout and installed coordinator with the same provider."""

if __name__ == "__main__":
    import sys
    import unittest

    from k8s_infrastructure_qualification import argo_cycle as installed

    sys.path.insert(0, sys.argv.pop(1))
    from src import k8s_infrastructure_qualification as qualification
    from src.k8s_infrastructure_qualification import argo_cycle as reviewed

    assert installed.Cycle is not reviewed.Cycle
    mode = sys.argv[1]
    assert mode in ("checkout", "installed")
    if mode == "installed":
        qualification.argo_cycle = installed
        sys.modules[reviewed.__name__] = installed

    from scripts.providers.local_kind.minimal_demo.argo import cycle
    from tests import test_minimal_argo_cycle as measured
    from tests import test_minimal_argo_worker as worker

    expected = installed if mode == "installed" else reviewed
    assert type(cycle.main.__self__) is expected.Cycle
    assert worker.process is measured.cycle_process
    assert worker.process.__package__ == expected.__name__
    suite = unittest.TestSuite(
        unittest.defaultTestLoader.loadTestsFromModule(module) for module in (measured, worker)
    )
    assert unittest.TextTestRunner().run(suite).wasSuccessful()
