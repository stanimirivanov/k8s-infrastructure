if __name__ == "__main__":
    import inspect
    import io
    import json
    import sys
    import tarfile
    import tempfile
    from contextlib import nullcontext
    from pathlib import Path

    from k8s_infrastructure_provider import Readiness, assets, contains, fingerprint, reference
    from k8s_infrastructure_provider.sources import (
        archive_errors,
        extract_reviewed_archive,
        source_paths,
    )

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        content = io.BytesIO()
        with tarfile.open(fileobj=content, mode="w") as archive:
            archive.addfile(tarfile.TarInfo("src/example/nested/data.json"))
        tree = (
            b"100644 blob e69de29bb2d1d6434b8b29ae775ad8c2e48c5391	"
            + b"src/example/nested/data.json\0"
        )
        extract_reviewed_archive(content.getvalue(), root, tree)
        assert list(source_paths(root)) == [Path("src/example/nested/data.json")]
        (root / "src/example/extra.py").touch()
        assert archive_errors(root, tree) == ["src/example/extra.py: unexpected provider source"]

    events = iter(["uid||Succeeded", "uid||Failed", ""])
    observer = Readiness(lambda args: next(events), lambda seconds: nullcontext())
    observer.workflow("sample", "probe")
    try:
        observer.workflow("sample", "probe")
    except ValueError as exc:
        assert "Failed" in str(exc)
    else:
        raise AssertionError("Installed readiness accepted terminal failure")
    observer.controller({"kind": "Deployment", "metadata": {"name": "operator"}})
    assert next(events, None) is None
    from k8s_infrastructure_provider.assets import DownloadError, Failure, fetch_assets
    from k8s_infrastructure_qualification import assert_job_completed

    # Require a reviewed decision for each export, including temporary checkout adapters.
    operations = {
        "fetch_assets",
        "stage_releases",
        "validate_network_pins",
        "verify_network_asset",
        "verify_publisher_pin",
        "network_assets",
        "database_assets",
        "delegated_argo_assets",
        "parse_database_asset",
        "parse_delegated_asset",
        "download_manifest",
        "validate_manifest",
        "validate_selection",
        "render_argo_controllers",
        "shared_argo_apis",
        "render_database",
        "database_labels",
        "DatabaseRelease",
        "DownloadError",
        "Failure",
        "failure_evidence",
        "workflow_crd_names",
    }
    compatibility = {
        "database_worker_output",
        "network_worker_output",
        "write_database_worker",
        "write_network_worker",
        "worker_entry",
        "AssetWorkerError",
        "SOURCE_PATHS",
        "CRDS",
        "KINDS",
        "GATEWAY_CRDS",
        "MANIFEST_MAX_BYTES",
        "MAX_MANIFEST_BYTES",
        "NETWORK_MAX_BYTES",
        "read_release_declaration",
    }

    def check_exports(module, expected):
        actual = module.__all__
        assert set(actual) == expected, set(actual) ^ expected
        assert len(actual) == len(expected), "duplicate exports"
        assert all(hasattr(module, name) for name in actual)

    import k8s_infrastructure_provider as provider
    import k8s_infrastructure_qualification as qualification
    from k8s_infrastructure_provider import (
        capacity,
        cli,
        configuration,
        declarations,
        registered,
        sources,
    )
    from k8s_infrastructure_qualification import capacity as scheduler

    check_exports(capacity, {"foundation_pods", "policy", "Repair", "Command"})
    check_exports(
        capacity.policy,
        {
            "CPU_HEADROOM_M",
            "EVICTION_MEMORY",
            "MEMORY_HEADROOM",
            "POLICY",
            "AllocatableMismatch",
            "envelope",
            "kubelet_configuration",
            "pod_requests",
            "quantity",
            "reservations",
            "verify_allocatable",
        },
    )
    from k8s_infrastructure_provider import transition as retained
    from k8s_infrastructure_qualification import transition as drill

    check_exports(
        retained, {"Review", "Journal", "NodeFiles", "Transition", "Command", "AfterEffect"}
    )
    check_exports(drill, {"Drill"})
    check_exports(scheduler, {"Qualification"})
    check_exports(configuration, {"validate"})
    from k8s_infrastructure_provider import isolated, minimal_network
    from k8s_infrastructure_provider import network as cni
    from k8s_infrastructure_qualification import network as probes

    check_exports(
        cni,
        {
            "validate_configuration",
            "Assets",
            "Network",
            "Command",
            "require_profile",
            "listener_available",
            "resources",
            "compat",
        },
    )
    check_exports(
        cni.compat,
        {
            "MANAGER",
            "OWNER",
            "SELECTION_LABEL",
            "ownership_labels",
            "validate_rendered",
            "comparable_spec",
            "verify_pod_template",
        },
    )
    check_exports(minimal_network, {"MinimalNetwork", "NetworkRun", "compat"})
    check_exports(
        minimal_network.compat,
        {
            "owner_uid",
            "check_foundation_bounds",
            "verify_pod_authority",
            "completed_containers",
            "reserve_receipt",
            "save_receipt",
            "FOUNDATION",
            "STATIC_PODS",
            "TOKEN_MOUNT_PATH",
            "TOKEN_PROJECTION",
        },
    )
    check_exports(
        probes,
        {"MinimalQualification", "Qualification", "fixtures", "tls", "CURL_PROBE", "one_header"},
    )
    from k8s_infrastructure_provider import delegated_argo as delegated
    from k8s_infrastructure_qualification import delegated_argo as workflow

    check_exports(
        delegated,
        {"Assets", "Authority", "Command", "Renderer", "Delegation", "load_delegation", "compat"},
    )
    check_exports(
        delegated.compat,
        {
            "LABEL",
            "OWNER",
            "labels",
            "admission",
            "binding",
            "delegated_roles",
            "resource",
            "rule",
            "stamp",
            "forbidden_fields",
            "submission_guards",
            "controllers",
            "SELECTION_PATH",
            "verify_security",
            "verify_ownership",
            "FIELD_MANAGER",
        },
    )
    check_exports(workflow, {"FIXTURE", "WORKFLOW", "Qualification", "submission"})
    from k8s_infrastructure_provider import database as db
    from k8s_infrastructure_qualification import database as persistence

    check_exports(
        db, {"Checkout", "Selection", "Assets", "Database", "Policy", "Command", "compat"}
    )
    check_exports(
        db.compat,
        {
            "RELEASE_PATH",
            "MANAGER",
            "CONTROLLERS",
            "BUILTINS",
            "STORAGE_CLASS",
            "STORAGE_SETTINGS",
            "CHECKOUT_SUT",
            "release_selection",
            "checkout_selection",
            "preview",
        },
    )
    from k8s_infrastructure_qualification import argo_cycle

    check_exports(argo_cycle, {"Cycle"})

    from k8s_infrastructure_provider import minimal_argo
    from k8s_infrastructure_qualification import minimal_argo as argo_evidence

    check_exports(
        minimal_argo,
        {"Command", "Lifecycle", "Fence", "compat", "documents_for", "required_images"},
    )
    check_exports(minimal_argo.compat, {"inventory", "pods", "fence_policy", "receipts"})
    check_exports(argo_evidence, {"Evidence", "Qualification"})

    from k8s_infrastructure_provider import minimal_database

    check_exports(
        minimal_database, {"MinimalDatabase", "Rollout", "resources", "compat", "Controllers"}
    )
    check_exports(
        minimal_database.resources, {"Budget", "STARTUP", "required_images", "controllers"}
    )
    check_exports(
        minimal_database.compat, {"pod_spec", "check_pod", "deployment_evidence", "Controllers"}
    )
    check_exports(
        persistence.admission,
        {"CERT_VALIDATION_LABEL", "RECOVERY_NAME", "INJECT_APISERVER_CA", "ControllerProbes"},
    )
    check_exports(
        persistence,
        {"admission", "ControllerProbes", "Checkout", "Probes", "Qualification", "POD_UID_ENV"},
    )
    check_exports(
        isolated,
        {
            "validate_configuration",
            "parse_target",
            "preview_disposable",
            "preflight_disposable",
            "stage_disposable",
            "OwnerFiles",
            "Removal",
            "Provider",
            "Lifecycle",
            "State",
            "Runtime",
            "Commands",
            "Profiles",
            "Target",
            "RegisteredKindTarget",
            "compat",
        },
    )
    check_exports(
        isolated.compat,
        {
            "LABEL",
            "PROFILES",
            "MINIMAL_PROFILE",
            "NETWORK_PROFILES",
            "TRANSITION_TEST_PROFILE",
            "validate_consumer",
            "DelegationTarget",
            "NODE_FORMAT",
            "require_legacy_lifecycle",
            "deadline",
            "registered_operation",
            "read_bounded",
        },
    )
    from k8s_infrastructure_provider import bounded_docker, resource_peaks

    check_exports(resource_peaks, {"Command", "Sampler", "operation_limit", "summarize", "compat"})
    check_exports(
        resource_peaks.compat, {"cli", "inventory", "model", "native", "sampling", "summary"}
    )
    from k8s_infrastructure_provider import image_staging

    check_exports(image_staging, {"Catalog", "Staging", "NodeImages", "compat"})
    check_exports(
        image_staging.compat,
        {
            "Attempt",
            "UID",
            "private_directory",
            "receipt_object",
            "prepared_attempt",
            "stage_binding",
            "verify_live",
        },
    )
    from k8s_infrastructure_provider import cold_start

    check_exports(
        cold_start,
        {
            "Command",
            "preview",
            "Bootstrap",
            "HostMonitor",
            "Preparation",
            "Foundation",
            "DockerAdapter",
            "kubeadm_configuration",
            "compat",
        },
    )
    check_exports(cold_start.compat, {"bootstrap", "checks", "docker", "foundation", "preparation"})
    assert (
        cold_start.preview(isolated.Target("qual-demo", "default", Path.cwd(), "minimal-demo"))[
            "installedAcceptance"
        ]
        is False
    )
    check_exports(bounded_docker, {"create_node", "compat"})
    check_exports(bounded_docker.compat, {"INSPECT", "node_arguments", "write_receipt"})
    check_exports(
        registered,
        {
            "plan_destroy",
            "destroy",
            "create_plan",
            "saved_operation",
            "Refusal",
            "config_identity",
            "live_uid",
            "locked_target",
            "observe_daemon",
            "read_receipt",
            "register",
            "write_receipt",
        },
    )
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "receipt.json"
        registered.write_receipt(path, b'{"approved":false}\n')
        assert registered.read_receipt(path) == {"approved": False}
    check_exports(cli, {"CheckoutParser", "delegation_parser", "main", "rehearsal"})
    check_exports(cli.rehearsal, {"ACTIONS", "PROFILES", "RETAINED_ACTIONS", "parse_legacy"})
    check_exports(
        provider,
        {"contains", "fingerprint", "reference", "Readiness", "quantity", "Kubectl", "LocalKind"},
    )
    import os
    from unittest.mock import Mock, call, patch

    with patch.dict(os.environ, {"DOCKER_HOST": ""}):
        for host in ("ssh://remote", "tcp://remote:2376", None):
            inspect_host = Mock(return_value=json.dumps(host))
            try:
                provider.LocalKind(inspect_host).clusters()
            except ValueError:
                inspect_host.assert_called_once_with(
                    ["docker", "context", "inspect", "--format", "{{json .Endpoints.docker.Host}}"]
                )
            else:
                raise AssertionError("Unsafe inventory accepted")
        responses = iter(['"unix:///var/run/docker.sock"', "one\ntwo\n"])
        assert provider.LocalKind(lambda args: next(responses)).clusters() == ["one", "two"]
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "dedicated"
            for present in (False, True):
                if present:
                    config.touch()
                actions = [call("health")] if present else [call("up"), call("health")]
                for healthy in (True, False):
                    responses = iter(['"unix:///var/run/docker.sock"', "sample" if present else ""])
                    local = provider.LocalKind(lambda args, replies=responses: next(replies))

                    def run_action(action, healthy=healthy):
                        if action == "health" and not healthy:
                            raise ValueError("unhealthy")

                    execute = Mock(side_effect=run_action)
                    try:
                        local.ensure("sample", config, execute)
                    except ValueError as exc:
                        assert not healthy and str(exc) == "unhealthy"
                    else:
                        assert healthy
                    assert execute.call_args_list == actions
    client = ["kubectl", "version", "--client"]
    runner = Mock(return_value="")
    provider.LocalKind(runner).check_creation_tools()
    assert runner.call_args_list == [call(client), call(["docker", "info"])]
    for error, remedy in (
        (FileNotFoundError(), "Install kubectl"),
        (ValueError("private"), "kubectl version --client"),
    ):
        runner = Mock(side_effect=error)
        try:
            provider.LocalKind(runner).check_creation_tools()
        except ValueError as exc:
            assert remedy in str(exc) and "private" not in str(exc)
            runner.assert_called_once_with(client)
        else:
            raise AssertionError("Creation accepted an unavailable kubectl")
    from k8s_infrastructure_provider import (
        argo_cd,
        argo_workflows,
        host_admission,
        resource_metrics,
        rollout,
    )

    check_exports(
        host_admission,
        {
            "Decision",
            "Observation",
            "evaluate",
            "validate",
            "main",
            "host_id",
            "observe",
            "Refusal",
            "source_digest",
            "compat",
        },
    )
    check_exports(
        host_admission.compat,
        {
            "CATEGORIES",
            "GIB",
            "MAX_AGE_SECONDS",
            "POLICY",
            "integer",
            "digest",
            "read_json",
            "observation",
        },
    )
    check_exports(argo_workflows, {"load_selection", "validate_namespace", "Workflows"})
    check_exports(resource_metrics, {"Metrics", "verify_chart", "compat"})
    check_exports(
        resource_metrics.compat,
        {
            "NAME",
            "NODE_NAMES",
            "csr_nodes",
            "document",
            "identities",
            "validate_health",
            "window_seconds",
            "CONFIG",
            "BACKUP",
            "KubeletLoader",
            "unique_mapping",
            "bootstrap_configuration",
            "Serving",
            "CA_ANNOTATION",
            "OWNER",
            "SECRET",
            "CSRRefusal",
            "decode",
            "public_values",
            "review_request",
            "serving_secret",
            "IMAGE",
            "helm",
            "validate_rendered",
            "chart_main",
        },
    )
    check_exports(argo_cd, {"validate_configuration", "Bootstrap", "Controllers"})
    check_exports(rollout, {"workload_summary", "compat"})
    check_exports(
        rollout.compat, {"compact_message", "mapping", "pod_summary", "TOKEN", "URL_CREDENTIALS"}
    )
    reason = "Waiting\nhttps://operator:private@host/ " + "ghp_" + "x" * 50
    pod = {"status": {"containerStatuses": [{"state": {"waiting": {"reason": reason}}}]}}
    lines = rollout.workload_summary("deployment", "argocd-server", {}, {"items": [pod] * 12})
    assert len(lines) == 12 and lines[-1] == "Omitted 2 Pod summaries"
    assert "Waiting https://[redacted]@host/ [redacted]" in lines[1]
    assert rollout.workload_summary("deployment", "argocd-server", None, None) == [
        "Deployment argocd-server: status unavailable",
        "Pods for argocd-server: status unavailable",
    ]
    from k8s_infrastructure_provider import perfeng, runtime

    check_exports(perfeng, {"validate_configuration", "Lifecycle", "compat"})
    check_exports(perfeng.compat, {"check_nodes", "kubeconfig", "normalize_state_root"})
    from k8s_infrastructure_provider import pilot

    check_exports(pilot, {"main", "Argo", "compat"})
    check_exports(
        pilot.compat,
        {
            "ADDRESS",
            "CLUSTER_LABEL",
            "DOCKER_ENDPOINT",
            "NAME",
            "PACKAGE",
            "PACKAGE_DIGEST",
            "PROVIDER",
            "Rehearsal",
            "Runtime",
            "Target",
            "check_path",
            "digest",
            "encoded",
            "fingerprint",
            "mapping",
            "private_directory",
            "read_file",
            "require",
            "store",
            "uid",
            "validate_plan",
        },
    )
    assert vars(provider)["records"] is runtime.records
    check_exports(
        runtime.records,
        {
            "ReleaseStore",
            "create_private",
            "decode_json",
            "private",
            "read_private",
            "digest",
            "encoded",
            "sync_directory",
        },
    )
    check_exports(
        runtime,
        {
            "OutputLimitExceeded",
            "records",
            "CommandRunner",
            "kubectl_denial",
            "CommandFailure",
            "Failure",
            "IdentityMismatch",
            "evidence",
            "phase",
            "terminate",
            "checked_output",
        },
    )
    assert provider.quantity("1.5Ki") == 1536
    assert provider.quantity("1.25", cpu=True) == 1250
    try:
        provider.quantity("1m")
    except ValueError as exc:
        assert str(exc) == "Unsupported node resource quantity unit"
    else:
        raise AssertionError("CPU unit accepted for memory")
    client = provider.Kubectl(
        Path("/fixture"), "kind-probe", lambda args, **kw: json.dumps(job_record)
    )
    job_record = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": "probe", "uid": "a"},
    }
    assert client.create_identified(job_record) == job_record
    try:
        with runtime.phase("read", "dependency-failure"):
            raise runtime.CommandFailure("private", exit_code=3)
    except runtime.Failure as exc:
        assert exc.evidence == {"category": "dependency-failure", "phase": "read", "exitCode": 3}
    else:
        raise AssertionError("Missing command failure")
    assert (
        runtime.checked_output(
            [sys.executable, "-c", "print(42)"], Path.cwd(), env={}, timeout=5, limit=3
        )
        == b"42\n"
    )
    check_exports(qualification, {"assert_job_completed"})
    from k8s_infrastructure_qualification import registered_audit

    check_exports(
        registered_audit,
        {
            "AuditScope",
            "audit_scope",
            "verify_capture",
            "approved_scope",
            "NativeSource",
            "Witness",
            "collect",
            "compat",
        },
    )
    check_exports(
        registered_audit.compat,
        {
            "MAX_LOG_BYTES",
            "MAX_SLICE_BYTES",
            "AUDIT_FILE",
            "AUDIT_FLAGS",
            "POLICY_FILE",
            "LogSnapshot",
            "audit_metrics",
            "read_private",
            "is_uid",
            "timestamp",
        },
    )
    check_exports(declarations, {"DeclarationError", "validate_declaration"})
    for text, field in json.loads(Path("declarations.json").read_text()):
        source = text.encode()
        try:
            accepted = declarations.validate_declaration(source, schema=Path("schema.json"))
        except declarations.DeclarationError as exc:
            assert field and str(exc).startswith(f"Invalid declaration at {field}:"), exc
        else:
            assert field is None and accepted == source, field

    check_exports(sources, {"source_paths", "archive_errors", "extract_reviewed_archive"})
    check_exports(assets, operations)
    from k8s_infrastructure_provider.assets import compat

    check_exports(compat, compatibility)
    assert operations.isdisjoint(compatibility)
    for name in compatibility:
        assert getattr(assets, name) is getattr(compat, name), name
    from unittest.mock import patch

    # Exercise the guard with a real, resolvable name leaking into the default API.
    with patch.object(assets, "__all__", [*assets.__all__, "worker_entry"]):
        try:
            check_exports(assets, operations)
        except AssertionError as error:
            assert error.args == ({"worker_entry"},)
        else:
            raise AssertionError("Unexpected compatibility export accepted")
    with patch("subprocess.Popen", side_effect=AssertionError("worker started without checkout")):
        for launch in (compat.database_worker_output, compat.network_worker_output):
            try:
                launch(b"{}", root=Path.cwd(), timeout=1, terminate=lambda process: process.kill())
            except FileNotFoundError as error:
                assert "reviewed checkout" in str(error)
            else:
                raise AssertionError("Missing worker checkout accepted")
    declaration = Path("database.json")
    raw = declaration.read_bytes()
    assert compat.read_release_declaration(declaration) == raw
    boundary = raw.ljust(65536)
    assert compat.read_release_declaration(boundary) == boundary
    oversize = Path("oversize.json")
    oversize.write_bytes(boundary + b" ")
    for source in (oversize, oversize.read_bytes()):
        try:
            compat.read_release_declaration(source)
        except DownloadError as error:
            assert error.failure is Failure.RELEASE_SIZE
        else:
            raise AssertionError("Installed provider accepted an oversized declaration")
    release = json.loads(raw)
    cnpg = release["assets"]["cnpg"]
    assert assets.verify_publisher_pin(cnpg) == "cloudnative-pg/cloudnative-pg"
    assert assets.verify_publisher_pin(release["assets"]["barman"]) is None
    chart_pin = {"sha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"}
    assert assets.verify_network_asset(b"abc", chart_pin) == b"abc"
    try:
        assets.verify_network_asset(b"abc!", chart_pin)
    except ValueError as error:
        assert "SHA-256" in str(error)
    else:
        raise AssertionError("Installed chart verification accepted changed bytes")
    try:
        assets.verify_publisher_pin(cnpg | {"sha256": "0" * 64})
    except DownloadError as error:
        assert error.failure is Failure.SIGNATURE
    else:
        raise AssertionError("Installed verifier accepted a different manifest digest")
    pin = {"kind-storage": release["assets"]["kind-storage"]}
    assert len(assets.database_assets(pin, release["images"], quiet=True)["kind-storage"]) == 9
    import yaml

    groups = yaml.safe_load(Path("controllers.yaml").read_text())
    rendered = assets.render_database(groups, release=release, consumer="probe", minimal=True)
    assert (
        rendered["cnpg"][-1]["metadata"]["labels"]["k8s-infrastructure.io/database-selection"]
        == assets.database_labels("probe", release)["k8s-infrastructure.io/database-selection"]
    )
    assert rendered["cnpg"][-1]["spec"]["strategy"] == {"type": "Recreate"}
    groups["cnpg"][-1]["spec"]["replicas"] = 2
    try:
        assets.render_database(groups, release=release, consumer="probe", minimal=True)
    except ValueError:
        pass
    else:
        raise AssertionError("Installed API accepted a changed controller")
    for component, workflows, namespace in (
        ("argocd", False, "probe-gitops-system"),
        ("workflows", True, "probe-workflow-system"),
    ):
        inputs = list(yaml.safe_load_all(Path(f"argo-{component}.yaml").read_text()))
        rendered = assets.render_argo_controllers(
            inputs, consumer="probe", namespace=namespace, workflows=workflows, minimal=True
        )
        assert len(rendered) == len(inputs)
        assert all(item["metadata"]["namespace"] == namespace for item in rendered)
        inputs.remove(next(doc for doc in inputs if doc["kind"] == "Role"))
        try:
            assets.render_argo_controllers(
                inputs, consumer="probe", namespace=namespace, workflows=workflows, minimal=True
            )
        except ValueError:
            pass
        else:
            raise AssertionError("Installed Argo accepted a missing Role")
    job = json.loads(Path("job.json").read_text())
    assert contains({"status": {"conditions": job["status"]["conditions"]}}, job)
    assert reference(job) == ("Job", "probe", "test")
    assert fingerprint({"kind": "PriorityClass", "value": 100, "description": "Build jobs"}) == (
        "ea7953a30f2d41356267cdfbe201e0159b04ef668c44b98b37a06af3cd3f45a6"
    )
    assert_job_completed(job)
    for changes, expected in (
        ({"status": {}}, ValueError),
        ({"status": {"conditions": [42]}}, ValueError),
        ({"status": {"conditions": [{"type": "Complete"}]}}, ValueError),
        ({"status": {"conditions": []}}, AssertionError),
        ({"status": {"conditions": [{"type": "Failed", "status": "True"}]}}, AssertionError),
    ):
        try:
            assert_job_completed(job | changes)
        except expected:
            continue
        raise AssertionError(f"Expected {expected.__name__}")
    try:
        fetch_assets([("https://example.test/asset", "a" * 64)], limit=24)
    except DownloadError as error:
        assert error.failure is Failure.URL
        assert assets.failure_evidence(error, "transfer") == {
            "category": "dependency-failure",
            "phase": "transfer",
            "assetFailure": "url",
        }
    else:
        raise AssertionError("Expected the installed transport to refuse a foreign host")
    origin = Path(sys.argv[1])
    assert all(
        Path(inspect.getfile(function)).is_relative_to(origin)
        for function in (
            Readiness,
            contains,
            fingerprint,
            reference,
            assert_job_completed,
            fetch_assets,
            assets.render_database,
            assets.render_argo_controllers,
        )
    )
    assert "scripts" not in sys.modules and "harness" not in sys.modules
