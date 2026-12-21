if __name__ == "__main__":
    import sys
    import unittest
    from unittest.mock import patch

    from k8s_infrastructure_provider import (
        cold_start,
        host_admission,
        image_staging,
        isolated,
        minimal_database,
        network,
        runtime,
    )
    from k8s_infrastructure_provider import database as installed
    from k8s_infrastructure_qualification import database as probes

    sys.path.insert(0, sys.argv.pop(1))
    from scripts import (
        database,
        database_assets,
        database_policy,
        database_qualification,
        database_runtime,
    )
    from scripts import minimal_database as adapter
    from scripts import minimal_database_probes as checks
    from scripts.providers.local_kind import registered_database as legacy
    from tests import test_database_admission as admission
    from tests import test_database_controllers as controllers
    from tests import test_database_persistence as persistence
    from tests import test_database_provider as provider
    from tests import test_registered_database as checkout

    assert type(legacy.provider) is checkout.provider.Checkout is not installed.Checkout
    assert type(legacy.operations) is checkout.qualification.Checkout is not probes.Checkout
    for bound, name in [
        (database.main.__self__, "Command"),
        (database_runtime.operations, "Database"),
        (database_assets.operations, "Assets"),
        (database_policy.operations, "Policy"),
    ]:
        assert type(bound) is getattr(provider.provider, name) is not getattr(installed, name)
    assert (
        type(database_qualification.operations)
        is persistence.evidence.Qualification
        is not probes.Qualification
    )
    assert type(database_qualification.probes) is persistence.evidence.Probes is not probes.Probes

    assert (
        type(adapter.operations)
        is controllers.provider.MinimalDatabase
        is not minimal_database.MinimalDatabase
    )
    assert (
        type(checks.operations)
        is admission.evidence.ControllerProbes
        is not probes.ControllerProbes
    )

    def exercise():
        suite = unittest.TestSuite(
            unittest.defaultTestLoader.loadTestsFromModule(module)
            for module in (provider, persistence, checkout, controllers, admission)
        )
        assert unittest.TextTestRunner().run(suite).wasSuccessful()

    exercise()
    with (
        patch.multiple(
            controllers,
            provider=minimal_database,
            database=installed,
            isolated=isolated,
            network=network,
            cold_start=cold_start,
            host_admission=host_admission,
            image_staging=image_staging,
            runtime=runtime,
        ),
        patch.multiple(admission, evidence=probes, isolated=isolated),
        patch.multiple(provider, provider=installed, Target=isolated.Target),
        patch.object(persistence, "evidence", probes),
        patch.multiple(checkout, provider=installed, qualification=probes, Target=isolated.Target),
    ):
        exercise()
