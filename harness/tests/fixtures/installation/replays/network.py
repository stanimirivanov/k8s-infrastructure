if __name__ == "__main__":
    import sys
    import unittest
    from contextlib import nullcontext
    from unittest.mock import patch

    from k8s_infrastructure_provider import (
        cold_start,
        host_admission,
        image_staging,
        isolated,
        minimal_network,
        network,
        runtime,
    )
    from k8s_infrastructure_qualification import network as probes

    sys.path.insert(0, sys.argv.pop(1))
    from scripts import minimal_network as legacy
    from scripts import network as entry
    from scripts import network_assets, network_qualification, network_runtime, network_tls
    from tests import test_minimal_network_run as minimal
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

    assert (
        type(legacy.provider)
        is minimal.minimal_network.MinimalNetwork
        is not minimal_network.MinimalNetwork
    )
    assert (
        type(legacy.operations)
        is minimal.probes.MinimalQualification
        is not probes.MinimalQualification
    )
    for overrides in (
        {},
        dict(
            cold_start=cold_start,
            host_admission=host_admission,
            image_staging=image_staging,
            isolated=isolated,
            minimal_network=minimal_network,
            network=network,
            probes=probes,
            runtime=runtime,
        ),
    ):
        with patch.multiple(minimal, **overrides) if overrides else nullcontext():
            suite = unittest.defaultTestLoader.loadTestsFromModule(minimal)
            assert unittest.TextTestRunner().run(suite).wasSuccessful()
