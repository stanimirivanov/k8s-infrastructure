if __name__ == "__main__":
    import sys
    import unittest

    from k8s_infrastructure_qualification import registered_audit as installed

    sys.path.insert(0, sys.argv.pop(1))
    from scripts.providers.local_kind import registered_audit as adapter
    from src.k8s_infrastructure_qualification import registered_audit as selected
    from tests import test_audit_witness as witness
    from tests import test_registered_audit as legacy

    assert adapter.verify_capture is selected.verify_capture is not installed.verify_capture
    assert adapter.collect.func is selected.collect is not installed.collect
    assert adapter.qualify.__func__ is selected.Witness.qualify is not installed.Witness.qualify
    assert adapter._read_range.__func__ is selected.NativeSource.read_range

    class Installed(witness.WitnessTest):
        api = installed

    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(
        [
            loader.loadTestsFromTestCase(Installed),
            loader.loadTestsFromModule(witness),
            loader.loadTestsFromModule(legacy),
        ]
    )
    assert unittest.TextTestRunner().run(suite).wasSuccessful()
