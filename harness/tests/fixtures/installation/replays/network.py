if __name__ == "__main__":
    import sys
    import unittest
    from unittest.mock import patch

    from k8s_infrastructure_provider import isolated, network
    from k8s_infrastructure_qualification import network as probes

    sys.path.insert(0, sys.argv.pop(1))
    from scripts import network as entry
    from scripts import network_assets, network_qualification, network_runtime, network_tls
    from tests import test_network_operations as operations
    from tests import test_network_render as render

    assert type(entry.main.__self__) is operations.provider.Command is not network.Command
    assert type(network_runtime.operations) is operations.provider.Network is not network.Network
    assert type(network_assets.operations) is operations.provider.Assets is not network.Assets
    assert (
        type(network_qualification.operations)
        is operations.evidence.Qualification
        is not probes.Qualification
    )
    assert network_tls is operations.evidence.tls is not probes.tls
    for module in (operations, render):
        for provider, evidence, target in [
            (module.provider, module.evidence, module.Target),
            (network, probes, isolated.Target),
        ]:
            with patch.multiple(module, provider=provider, evidence=evidence, Target=target):
                suite = unittest.defaultTestLoader.loadTestsFromModule(module)
                assert unittest.TextTestRunner().run(suite).wasSuccessful()
