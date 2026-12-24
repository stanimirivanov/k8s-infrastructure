if __name__ == "__main__":
    import sys
    import unittest
    from unittest.mock import patch

    from k8s_infrastructure_provider import isolated as installed
    from k8s_infrastructure_provider.runtime import CommandFailure, CommandRunner

    sys.path.insert(0, sys.argv.pop(1))
    from scripts import (
        consumer_kind,
        consumer_lifecycle,
        consumer_profile,
        consumer_runtime,
        consumer_state,
    )
    from src.k8s_infrastructure_provider import isolated as selected
    from tests import test_consumer_kind as consumer
    from tests import test_isolated_provider as public
    from tests import test_isolated_removal as removal

    for adapter, name in [
        (consumer_kind, "Provider"),
        (consumer_profile, "Profiles"),
        (consumer_lifecycle, "Lifecycle"),
        (consumer_runtime, "Runtime"),
        (consumer_state, "State"),
    ]:
        assert (
            type(vars(adapter)["operations"])
            is getattr(selected, name)
            is not getattr(installed, name)
        )
    assert consumer_profile.Target is selected.Target is not installed.Target
    loader = unittest.defaultTestLoader

    def exercise():
        suite = unittest.TestSuite(
            loader.loadTestsFromModule(m) for m in (consumer, removal, public)
        )
        assert unittest.TextTestRunner().run(suite).wasSuccessful()

    exercise()
    old = consumer_lifecycle.operations
    source = old.profiles
    profiles = installed.Profiles(source.root, source.image, source.capacity, source.kubeadm)
    runner = consumer_runtime.commands
    assert type(runner) is selected.Commands is not installed.Commands
    run = CommandRunner(runner.timeout)
    commands = installed.Commands(run, CommandFailure, runner.timeout)
    runtime = installed.Runtime(profiles, commands.command)
    state = installed.State(profiles, old.state.reject_pending)
    lifecycle = installed.Lifecycle(
        profiles, runtime, state, old.configure, old.listener, old.install
    )
    provider = installed.Provider(lifecycle)
    shared = dict(Target=installed.Target, lifecycle=lifecycle, runtime=runtime, state=state)
    with (
        patch.multiple(
            consumer,
            **shared,
            run=run,
            CommandFailure=CommandFailure,
            main=provider.main,
            load_profile=profiles.load_profile,
            identity=profiles.identity,
            configuration=profiles.configuration,
        ),
        patch.multiple(removal, **shared, consumer_kind=provider),
        patch.object(public, "isolated", installed),
    ):
        exercise()
