if __name__ == "__main__":
    import io
    import os
    import subprocess
    import sys
    import tempfile
    import unittest
    from contextlib import redirect_stdout
    from pathlib import Path
    from unittest.mock import patch

    from k8s_infrastructure_provider import cold_start as installed
    from k8s_infrastructure_provider import isolated

    root = Path(sys.argv.pop(1))
    sys.path.insert(0, str(root))
    from scripts import bounded_docker as worker
    from scripts import minimal_bootstrap as cli
    from scripts import minimal_foundation
    from scripts.providers.local_kind.minimal_demo import preparation
    from src.k8s_infrastructure_provider import cold_start as selected
    from tests import test_bounded_bootstrap as docker_tests
    from tests import test_minimal_preparation as fixtures

    assert type(vars(cli)["operations"]) is selected.Bootstrap is not installed.Bootstrap
    assert type(worker.operations) is selected.DockerAdapter is not installed.DockerAdapter
    assert type(preparation.operations) is selected.Preparation is not installed.Preparation
    assert minimal_foundation.kubeadm_configuration is selected.kubeadm_configuration
    old = vars(cli)["operations"].lifecycle
    source = old.profiles
    profiles = isolated.Profiles(
        root, source.image, source.capacity, installed.kubeadm_configuration
    )

    def refuse(*args, **kwargs):
        raise AssertionError("offline check reached the provider")

    commands = isolated.Commands(refuse, ValueError, 30)
    runtime = isolated.Runtime(profiles, commands.command)
    state = isolated.State(profiles, old.state.reject_pending)
    lifecycle = isolated.Lifecycle(profiles, runtime, state, refuse, refuse, refuse)
    adapter = installed.DockerAdapter(profiles, installed.Foundation(refuse))
    provider = installed.Bootstrap(lifecycle, commands, adapter)
    command = installed.Command(provider, refuse)
    digest = provider.source_digest()
    assert digest == cli.source_digest()
    nested = root / "src/k8s_infrastructure_provider/cold_start/_docker.py"
    original = nested.read_bytes()
    try:
        nested.write_bytes(original + b"# changed")
        assert provider.source_digest() == cli.source_digest() != digest
    finally:
        nested.write_bytes(original)
    assert provider.source_digest() == digest

    def capture(main, args):
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = main(args)
        return code, stream.getvalue()

    args = [
        "--consumer",
        "qual-demo",
        "--docker-context",
        "default",
        "--state-root",
        str(Path.cwd()),
    ]
    for action, code in [
        (["source-digest"], 0),
        (["qualify", *args], 0),
        (["down", *args], 0),
        (["create", *args, "--execute"], 1),
        (["prepare"], 1),
        (["stage-images"], 1),
    ]:
        result = capture(command.main, action)
        assert result == capture(cli.main, action) and result[0] == code, result
    case = fixtures.PreparationTests(
        "test_preview_uses_the_reviewed_checkout_and_leaves_attempts_untouched"
    )
    with patch.object(fixtures, "minimal_bootstrap", command):
        case.debug()
    from scripts.providers.local_kind import profile
    from tests.test_minimal_bootstrap import CreationTests

    def exercise():
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(CreationTests)
        result = unittest.TextTestRunner().run(suite)
        assert result.wasSuccessful() and not result.skipped

    exercise()
    with (
        patch.object(cli, "create", provider.create),
        patch.multiple(
            cli,
            operations=provider,
            qualify=provider.qualify,
            down=provider.down,
            source_digest=provider.source_digest,
            compat=installed.compat,
            host=installed.compat.bootstrap.host,
        ),
        patch.object(worker, "operations", adapter),
        patch.object(profile, "Target", isolated.Target),
    ):
        exercise()
    for prepare in (worker.prepare, adapter.prepare):
        with patch.object(worker, "prepare", prepare):
            docker_tests.DockerProtocolTests(
                "test_private_executable_preserves_docker_streams_and_context_without_global_install"
            ).debug()
    # The generated process must fail before even a read-only Docker observation
    # when its reviewed worker is missing, despite the competing installed wheel.
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp) / "worker"
        target = isolated.Target("qual-demo", "default", Path(tmp), "minimal-demo")
        with patch.object(worker.shutil, "which", return_value="/bin/true"):
            overlay = adapter.prepare(target, "attempt", directory)
        try:
            nested.unlink()
            result = subprocess.run(
                [directory / "docker", "version"],
                env=os.environ | overlay,
                capture_output=True,
                timeout=10,
            )
            assert result.returncode and b"_docker" in result.stderr, result
        finally:
            nested.write_bytes(original)
    from k8s_infrastructure_provider import image_staging as images
    from k8s_infrastructure_provider import runtime as native
    from scripts.providers.local_kind.minimal_demo import image_staging as adapter_stage
    from src.k8s_infrastructure_provider import image_staging as reviewed
    from tests import test_minimal_staging as staging

    assert type(adapter_stage.operations) is reviewed.Staging is not images.Staging
    nested = root / "src/k8s_infrastructure_provider/image_staging/_policy.py"
    original = nested.read_bytes()
    try:
        nested.write_bytes(original + b"# changed")
        assert provider.source_digest() == cli.source_digest() != digest
    finally:
        nested.write_bytes(original)

    def replay_staging():
        suite = unittest.TestSuite(
            staging.ReviewedImageStagingTests(name)
            for name in (
                "test_preview_binds_exact_attempt_and_requires_its_digest",
                "test_refuses_mutable_image_without_provider_access_or_attempt_writes",
                "test_existing_cache_reports_actual_digests_without_pulling",
                "test_interruption_preserves_evidence_and_blocks_new_pulls_until_safe",
                "test_unidentified_cache_entry_cannot_authorize_pull",
            )
        )
        result = unittest.TextTestRunner().run(suite)
        assert result.wasSuccessful() and not result.skipped

    replay_staging()
    catalog = images.Catalog(root, refuse, refuse)
    operation = images.Staging(provider, catalog, isolated.compat.deadline)
    with (
        patch.multiple(
            staging,
            minimal_bootstrap=installed.Command(provider, operation.stage_images),
            native_runtime=native,
            host=installed.compat.bootstrap.host,
        ),
        patch.object(staging.bootstrap, "operations", provider),
        patch.object(commands, "run", lambda *a, **kw: staging.runtime.run(*a, **kw)),
    ):
        replay_staging()
    from k8s_infrastructure_provider import resource_peaks as peaks
    from scripts import peak_observation as observations
    from scripts import resource_peaks as peak_cli
    from src.k8s_infrastructure_provider import resource_peaks as selected_peaks
    from tests import test_resource_peaks as peak_tests

    assert type(peak_cli.sampler) is selected_peaks.Sampler is not peaks.Sampler
    assert observations.inventory is selected_peaks.compat.native.inventory
    assert peak_cli.summarize is selected_peaks.summarize
    nested = root / "src/k8s_infrastructure_provider/resource_peaks/_summary.py"
    original = nested.read_bytes()
    try:
        nested.write_bytes(original + b"# changed")
        assert provider.source_digest() == cli.source_digest() != digest
    finally:
        nested.write_bytes(original)

    def replay_peaks():
        suite = unittest.TestSuite(
            unittest.defaultTestLoader.loadTestsFromTestCase(case)
            for case in (
                peak_tests.OfflineCliTests,
                peak_tests.CollectionTests,
                peak_tests.KernelCountersTests,
            )
        )
        result = unittest.TextTestRunner().run(suite)
        assert result.wasSuccessful() and not result.skipped

    replay_peaks()
    sampler = peaks.Sampler(provider)
    with patch.multiple(
        peak_cli,
        main=peaks.Command(sampler).main,
        sampler=sampler,
        collect=sampler.collect,
        compat=peaks.compat,
        read_cgroup=peaks.compat.native.read_cgroup,
    ):
        replay_peaks()
