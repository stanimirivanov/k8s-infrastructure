if __name__ == "__main__":
    import sys
    import unittest
    from pathlib import Path
    from unittest.mock import patch

    from k8s_infrastructure_provider import transition as installed
    from k8s_infrastructure_qualification import transition as probes

    root = sys.argv.pop(1)
    sys.path[:0] = [root, str(Path(root) / "tests")]
    from importlib import import_module

    from scripts import consumer_transition as cli
    from scripts import consumer_transition_drill as drill
    from scripts import profile_transition_model as model
    from scripts import profile_transition_private as private
    from src.k8s_infrastructure_provider import transition as selected
    from src.k8s_infrastructure_qualification import transition as evidence

    # The staged suites share the same top-level test_profile_transition module.
    fixtures = import_module("test_profile_transition")
    shell = import_module("test_profile_transition_shell")
    checks = import_module("test_transition_drill")
    minimal = import_module("test_minimal_profile")
    assert type(vars(cli)["operations"]) is selected.Command is not installed.Command
    assert type(drill.operations) is evidence.Drill is not probes.Drill

    def exercise():
        suite = unittest.TestSuite(
            unittest.defaultTestLoader.loadTestsFromModule(module)
            for module in (fixtures, shell, checks, minimal)
        )
        assert unittest.TextTestRunner().run(suite).wasSuccessful()

    if sys.argv.pop(1) == "checkout":
        exercise()
    else:
        review = installed.Review(model.profiles)
        journal = installed.Journal(review)
        files = installed.NodeFiles(private.capacity)
        operation = installed.Transition(journal, files)
        command = installed.Command(operation)
        proof = probes.Drill(command)
        with (
            patch.multiple(
                fixtures,
                model=review,
                store=journal,
                private=files,
                transition=operation,
                cli=command,
            ),
            patch.multiple(checks, drill=proof, model=review, store=journal, transition=operation),
            patch.object(shell, "private", files),
            patch.multiple(minimal, cli=command, model=review, store=journal, transition=operation),
        ):
            exercise()
