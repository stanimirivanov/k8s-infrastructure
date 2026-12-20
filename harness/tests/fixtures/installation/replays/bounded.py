if __name__ == "__main__":
    import sys
    import unittest

    from k8s_infrastructure_provider import bounded_docker as installed

    sys.path.insert(0, sys.argv.pop(1))
    from scripts.providers.local_kind.minimal_demo import docker as adapter
    from src.k8s_infrastructure_provider import bounded_docker as selected
    from tests import test_bounded_creation as replay
    from tests.test_bounded_bootstrap import DockerProtocolTests

    assert adapter.create_node is selected.create_node is not installed.create_node

    class Installed(replay.CreationTests):
        create = staticmethod(installed.create_node)

    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(
        [loader.loadTestsFromTestCase(Installed), loader.loadTestsFromModule(replay)]
    )
    suite.addTest(
        DockerProtocolTests(
            "test_private_executable_preserves_docker_streams_and_context_without_global_install"
        )
    )
    assert unittest.TextTestRunner().run(suite).wasSuccessful()
