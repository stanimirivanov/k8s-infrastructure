if __name__ == "__main__":
    import sys
    import unittest

    from k8s_infrastructure_qualification import assert_job_completed as installed

    sys.path.insert(0, sys.argv.pop(1))
    from scripts.providers.local_kind import registered_qualification as adapter
    from src.k8s_infrastructure_qualification import assert_job_completed as selected
    from tests.test_registered_qualification import RegisteredQualificationTests

    assert adapter.assert_job_completed is selected is not installed
    suite = unittest.TestSuite(
        [
            RegisteredQualificationTests(
                "test_shared_storage_preserves_fixture_identity_and_cleanup_policy"
            )
        ]
    )
    assert unittest.TextTestRunner().run(suite).wasSuccessful()
