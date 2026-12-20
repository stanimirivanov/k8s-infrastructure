"""Verify clean local installs through the provider and qualification APIs."""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from harness.tests.installed_cli import check_cli
from scripts.local_kind import NODE_IMAGE
from tests.fixtures import asset_http
from tests.test_kind_just_declarations import SCHEMA, declaration_examples, invalid_declarations

ROOT = Path(__file__).resolve().parents[2]
PROJECT_FILES = (".python-version", "pyproject.toml", "uv.lock", "README.md")
PROBE = """
import inspect
import json
import sys
from pathlib import Path

from contextlib import nullcontext
from k8s_infrastructure_provider import Readiness, assets, contains, fingerprint, reference

from k8s_infrastructure_provider.sources import archive_errors, extract_reviewed_archive, source_paths
import io
import tarfile
import tempfile

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode="w") as archive:
        archive.addfile(tarfile.TarInfo("src/example/nested/data.json"))
    tree = b"100644 blob e69de29bb2d1d6434b8b29ae775ad8c2e48c5391\t" + b"src/example/nested/data.json\\0"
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
    "fetch_assets", "validate_network_pins", "verify_network_asset", "verify_publisher_pin",
    "network_assets", "database_assets", "delegated_argo_assets", "parse_database_asset",
    "parse_delegated_asset", "download_manifest", "validate_manifest", "validate_selection",
    "render_argo_controllers", "shared_argo_apis", "render_database", "database_labels",
    "DatabaseRelease", "DownloadError", "Failure", "failure_evidence", "workflow_crd_names",
}
compatibility = {
    "database_worker_output", "network_worker_output", "write_database_worker",
    "write_network_worker", "worker_entry", "AssetWorkerError", "SOURCE_PATHS",
    "CRDS", "KINDS", "GATEWAY_CRDS", "MANIFEST_MAX_BYTES", "MAX_MANIFEST_BYTES",
    "NETWORK_MAX_BYTES", "read_release_declaration",
}
def check_exports(module, expected):
    actual = module.__all__
    assert set(actual) == expected, set(actual) ^ expected
    assert len(actual) == len(expected), "duplicate exports"
    assert all(hasattr(module, name) for name in actual)

import k8s_infrastructure_provider as provider
import k8s_infrastructure_qualification as qualification
from k8s_infrastructure_provider import cli, declarations, sources, registered, configuration
from k8s_infrastructure_provider import capacity
from k8s_infrastructure_qualification import capacity as scheduler
check_exports(capacity, {"foundation_pods","policy","Repair","Command"})
check_exports(capacity.policy, {"CPU_HEADROOM_M","EVICTION_MEMORY","MEMORY_HEADROOM","POLICY",
    "AllocatableMismatch","envelope","kubelet_configuration","pod_requests","quantity","reservations","verify_allocatable"})
from k8s_infrastructure_provider import transition as retained
from k8s_infrastructure_qualification import transition as drill
check_exports(retained, {"Review", "Journal", "NodeFiles", "Transition", "Command", "AfterEffect"})
check_exports(drill, {"Drill"})
check_exports(scheduler, {"Qualification"})
check_exports(configuration, {"validate"})
from k8s_infrastructure_provider import isolated
from k8s_infrastructure_provider import network as cni
from k8s_infrastructure_qualification import network as probes
check_exports(cni, {"validate_configuration", "Assets", "Network", "Command", "require_profile", "listener_available", "resources", "compat"})
check_exports(cni.compat, {"MANAGER", "OWNER", "SELECTION_LABEL", "ownership_labels", "validate_rendered", "comparable_spec", "verify_pod_template"})
check_exports(probes, {"Qualification", "fixtures", "tls", "CURL_PROBE", "one_header"})
from k8s_infrastructure_provider import delegated_argo as delegated
from k8s_infrastructure_qualification import delegated_argo as workflow
check_exports(delegated, {"Assets", "Authority", "Command", "Renderer", "Delegation", "load_delegation", "compat"})
check_exports(delegated.compat, {"LABEL", "OWNER", "labels", "admission", "binding", "delegated_roles",
    "resource", "rule", "stamp", "forbidden_fields", "submission_guards", "controllers",
    "SELECTION_PATH", "verify_security", "verify_ownership", "FIELD_MANAGER"})
check_exports(workflow, {"FIXTURE", "WORKFLOW", "Qualification", "submission"})
from k8s_infrastructure_provider import database as db
from k8s_infrastructure_qualification import database as persistence
check_exports(db, {"Checkout", "Selection", "Assets", "Database", "Policy", "Command", "compat"})
check_exports(db.compat, {"RELEASE_PATH", "MANAGER", "CONTROLLERS", "BUILTINS", "STORAGE_CLASS",
    "STORAGE_SETTINGS", "CHECKOUT_SUT", "release_selection", "checkout_selection", "preview"})
check_exports(persistence, {"Checkout", "Probes", "Qualification", "POD_UID_ENV"})
check_exports(isolated, {"validate_configuration", "OwnerFiles", "Removal", "Provider", "Lifecycle", "State", "Runtime", "Commands",
                         "Profiles", "Target", "RegisteredKindTarget", "compat"})
check_exports(isolated.compat, {"LABEL", "PROFILES", "MINIMAL_PROFILE", "NETWORK_PROFILES",
    "TRANSITION_TEST_PROFILE", "validate_consumer", "DelegationTarget", "NODE_FORMAT",
    "require_legacy_lifecycle", "deadline", "registered_operation", "read_bounded"})
from k8s_infrastructure_provider import bounded_docker
from k8s_infrastructure_provider import resource_peaks
check_exports(resource_peaks, {"Command","Sampler","operation_limit","summarize","compat"})
check_exports(resource_peaks.compat, {"cli","inventory","model","native","sampling","summary"})
from k8s_infrastructure_provider import image_staging
check_exports(image_staging, {"Catalog","Staging","NodeImages","compat"})
check_exports(image_staging.compat, {"Attempt","UID","private_directory","receipt_object","prepared_attempt","stage_binding","verify_live"})
from k8s_infrastructure_provider import cold_start
check_exports(cold_start, {"Command","preview","Bootstrap","Preparation","Foundation","DockerAdapter","kubeadm_configuration","compat"})
check_exports(cold_start.compat, {"bootstrap","checks","docker","foundation","preparation"})
assert cold_start.preview(isolated.Target("qual-demo","default",Path.cwd(),"minimal-demo"))["installedAcceptance"] is False
check_exports(bounded_docker, {"create_node", "compat"})
check_exports(bounded_docker.compat, {"INSPECT", "node_arguments", "write_receipt"})
check_exports(registered, {"plan_destroy","destroy","create_plan","saved_operation","Refusal","config_identity","live_uid","locked_target","observe_daemon","read_receipt","register","write_receipt"})
with tempfile.TemporaryDirectory() as directory:
    path = Path(directory)/"receipt.json"
    registered.write_receipt(path,b'{"approved":false}\\n')
    assert registered.read_receipt(path) == {"approved":False}
check_exports(cli, {"main", "rehearsal"})
check_exports(cli.rehearsal, {"ACTIONS", "PROFILES", "RETAINED_ACTIONS", "parse_legacy"})
check_exports(provider, { "contains", "fingerprint", "reference", "Readiness", "quantity", "Kubectl", "LocalKind"})
from unittest.mock import Mock, call, patch
import os
with patch.dict(os.environ, {"DOCKER_HOST": ""}):
    for host in ("ssh://remote", "tcp://remote:2376", None):
        inspect_host = Mock(return_value=json.dumps(host))
        try:
            provider.LocalKind(inspect_host).clusters()
        except ValueError:
            inspect_host.assert_called_once_with(["docker", "context", "inspect", "--format", "{{json .Endpoints.docker.Host}}"])
        else:
            raise AssertionError("Unsafe inventory accepted")
    responses = iter(['"unix:///var/run/docker.sock"', 'one\\ntwo\\n'])
    assert provider.LocalKind(lambda args: next(responses)).clusters() == ["one", "two"]
    with tempfile.TemporaryDirectory() as directory:
        config = Path(directory) / "dedicated"
        for present in (False, True):
            if present:
                config.touch()
            actions = [call("health")] if present else [call("up"), call("health")]
            for healthy in (True, False):
                responses = iter(['"unix:///var/run/docker.sock"', "sample" if present else ""])
                local = provider.LocalKind(lambda args: next(responses))
                def run_action(action):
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
for error, remedy in ((FileNotFoundError(), "Install kubectl"), (ValueError("private"), "kubectl version --client")):
    runner = Mock(side_effect=error)
    try:
        provider.LocalKind(runner).check_creation_tools()
    except ValueError as exc:
        assert remedy in str(exc) and "private" not in str(exc)
        runner.assert_called_once_with(client)
    else:
        raise AssertionError("Creation accepted an unavailable kubectl")
from k8s_infrastructure_provider import argo_cd, rollout
from k8s_infrastructure_provider import argo_workflows, resource_metrics
from k8s_infrastructure_provider import host_admission
check_exports(host_admission, {"Decision","Observation","evaluate","validate","main","host_id","observe","Refusal","source_digest","compat"})
check_exports(host_admission.compat, {"CATEGORIES","GIB","MAX_AGE_SECONDS","POLICY","integer","digest","read_json","observation"})
check_exports(argo_workflows, {"load_selection", "validate_namespace", "Workflows"})
check_exports(resource_metrics, {"Metrics","verify_chart","compat"})
check_exports(resource_metrics.compat, {
    "NAME","NODE_NAMES","csr_nodes","document","identities","validate_health","window_seconds",
    "CONFIG","BACKUP","KubeletLoader","unique_mapping","bootstrap_configuration","Serving",
    "CA_ANNOTATION","OWNER","SECRET","CSRRefusal","decode","public_values","review_request",
    "serving_secret","IMAGE","helm","validate_rendered","chart_main",
})
check_exports(argo_cd, {"validate_configuration", "Bootstrap", "Controllers"})
check_exports(rollout, {"workload_summary", "compat"})
check_exports(rollout.compat, {"compact_message", "mapping", "pod_summary", "TOKEN", "URL_CREDENTIALS"})
reason = "Waiting\\nhttps://operator:private@host/ " + "ghp_" + "x" * 50
pod = {"status": {"containerStatuses": [{"state": {"waiting": {"reason": reason}}}]}}
lines = rollout.workload_summary("deployment", "argocd-server", {}, {"items": [pod] * 12})
assert len(lines) == 12 and lines[-1] == "Omitted 2 Pod summaries"
assert "Waiting https://[redacted]@host/ [redacted]" in lines[1]
assert rollout.workload_summary("deployment", "argocd-server", None, None) == [
    "Deployment argocd-server: status unavailable", "Pods for argocd-server: status unavailable"
]
from k8s_infrastructure_provider import runtime
from k8s_infrastructure_provider import perfeng
check_exports(perfeng, {"validate_configuration", "Lifecycle", "compat"})
check_exports(perfeng.compat, {"check_nodes", "kubeconfig", "normalize_state_root"})
from k8s_infrastructure_provider import pilot
check_exports(pilot, {"main","Argo","compat"})
check_exports(pilot.compat, {
    "ADDRESS","CLUSTER_LABEL","DOCKER_ENDPOINT","NAME","PACKAGE","PACKAGE_DIGEST","PROVIDER",
    "Rehearsal","Runtime","Target","check_path","digest","encoded","fingerprint","mapping","private_directory",
    "read_file","require","store","uid","validate_plan",
})
assert provider.records is runtime.records
check_exports(runtime.records, {"digest","encoded","sync_directory"})
check_exports(runtime, {"OutputLimitExceeded", "records", "CommandRunner", "kubectl_denial", "CommandFailure", "Failure", "IdentityMismatch", "evidence", "phase", "terminate", "checked_output"})
assert provider.quantity("1.5Ki") == 1536
assert provider.quantity("1.25", cpu=True) == 1250
try:
    provider.quantity("1m")
except ValueError as exc:
    assert str(exc) == "Unsupported node resource quantity unit"
else:
    raise AssertionError("CPU unit accepted for memory")
client = provider.Kubectl(Path("/fixture"), "kind-probe", lambda args, **kw: json.dumps(job_record))
job_record = {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": "probe", "uid": "a"}}
assert client.create_identified(job_record) == job_record
try:
    with runtime.phase("read", "dependency-failure"):
        raise runtime.CommandFailure("private", exit_code=3)
except runtime.Failure as exc:
    assert exc.evidence == {"category": "dependency-failure", "phase": "read", "exitCode": 3}
else:
    raise AssertionError("Missing command failure")
assert runtime.checked_output([sys.executable, "-c", "print(42)"], Path.cwd(), env={}, timeout=5, limit=3) == b"42\\n"
check_exports(qualification, {"assert_job_completed"})
from k8s_infrastructure_qualification import registered_audit
check_exports(registered_audit, {"AuditScope", "audit_scope", "verify_capture", "approved_scope",
                                "NativeSource", "Witness", "collect", "compat"})
check_exports(registered_audit.compat, {"MAX_LOG_BYTES", "MAX_SLICE_BYTES", "AUDIT_FILE", "AUDIT_FLAGS",
    "POLICY_FILE", "LogSnapshot", "audit_metrics", "read_private", "is_uid", "timestamp"})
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
    assets.verify_publisher_pin(cnpg | {"sha256": "0"*64})
except DownloadError as error:
    assert error.failure is Failure.SIGNATURE
else:
    raise AssertionError("Installed verifier accepted a different manifest digest")
pin = {"kind-storage": release["assets"]["kind-storage"]}
assert len(assets.database_assets(pin, release["images"], quiet=True)["kind-storage"]) == 9
import yaml
groups = yaml.safe_load(Path("controllers.yaml").read_text())
params = dict(release=release, consumer="probe", minimal=True)
rendered = assets.render_database(groups, **params)
assert rendered["cnpg"][-1]["metadata"]["labels"]["k8s-infrastructure.io/database-selection"] == assets.database_labels("probe",release)["k8s-infrastructure.io/database-selection"]
assert rendered["cnpg"][-1]["spec"]["strategy"] == {"type": "Recreate"}
groups["cnpg"][-1]["spec"]["replicas"] = 2
try:
    assets.render_database(groups, **params)
except ValueError:
    pass
else:
    raise AssertionError("Installed API accepted a changed controller")
for component, workflows, namespace in (
    ("argocd", False, "probe-gitops-system"), ("workflows", True, "probe-workflow-system")
):
    inputs = list(yaml.safe_load_all(Path(f"argo-{component}.yaml").read_text()))
    params = dict(consumer="probe", namespace=namespace, workflows=workflows, minimal=True)
    rendered = assets.render_argo_controllers(inputs, **params)
    assert len(rendered) == len(inputs)
    assert all(item["metadata"]["namespace"] == namespace for item in rendered)
    inputs.remove(next(doc for doc in inputs if doc["kind"] == "Role"))
    try:
        assets.render_argo_controllers(inputs, **params)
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
        "category": "dependency-failure", "phase": "transfer", "assetFailure": "url"
    }
else:
    raise AssertionError("Expected the installed transport to refuse a foreign host")
origin = Path(sys.argv[1])
assert all(
    Path(inspect.getfile(function)).is_relative_to(origin)
    for function in (Readiness, contains, fingerprint, reference, assert_job_completed, fetch_assets, assets.render_database, assets.render_argo_controllers)
)
assert "scripts" not in sys.modules and "harness" not in sys.modules
"""


WHEEL_TRANSFER_PROBE = """
import importlib
import json
import sys
from pathlib import Path

from k8s_infrastructure_provider import assets
from k8s_infrastructure_provider.assets import DownloadError, Failure

from k8s_infrastructure_provider.declarations import DeclarationError, validate_declaration

try:
    validate_declaration(b"{}", schema=Path("schema.json"))
except DeclarationError as exc:
    assert str(exc) == "Declaration validator unavailable. Run make bootstrap in the provider checkout."
else:
    raise AssertionError("core wheel unexpectedly validated without its optional dependencies")

from k8s_infrastructure_provider import host_admission
try:
    host_admission.validate({})
except host_admission.Refusal as error:
    assert error.code == "missing-prerequisite"
else:
    raise AssertionError("Admission without its local validator was accepted")
from k8s_infrastructure_provider.resource_metrics import Metrics
from unittest.mock import Mock
kind = Mock(NAME="perfeng-local", CONTEXT="kind-perfeng-local")
metrics = Metrics(Path.cwd(), kind)
assert metrics.main(["health"]) == 0
assert metrics.main(["health", "--execute"]) == 1
assert not kind.method_calls

for package in sys.argv[1:]:
    module = importlib.import_module(package)
    assert module.__all__, package
    for name in module.__all__:
        assert not name.startswith("_") and hasattr(module, name), (package, name)

from k8s_infrastructure_qualification.network import tls
try:
    tls.fixture_certificate("neutral", "neutral.localhost")
except ValueError as exc:
    assert "make bootstrap" in str(exc)
else:
    raise AssertionError("Unexpected TLS dependency in core wheel")
cases = json.loads(Path("assets.json").read_text())
network, database, argo, workflows = cases["inputs"]
cnpg = json.loads(Path("database.json").read_text())["assets"]["cnpg"]
try:
    assets.verify_publisher_pin(cnpg)
except DownloadError as error:
    assert error.failure is Failure.VERIFIER
else:
    raise AssertionError("Minimal wheel silently accepted a missing verifier")
from unittest.mock import patch

pins = network["cilium"], network["gateway"], network["ciliumCRDs"]
with patch("subprocess.Popen", side_effect=AssertionError("premature worker launch")):
    assets.validate_network_pins(*pins)
    for pin in (pins[0], pins[1], pins[2][-1]):
        pin["signature"] = "undeclared.sig"
        for operation in (assets.validate_network_pins, assets.network_assets):
            try:
                operation(*pins)
            except DownloadError as error:
                assert error.failure is Failure.PIN
            else:
                raise AssertionError("Installed API accepted unsupported network pin fields")
        del pin["signature"]
invalid = cases["invalidDatabase"]
for operation in (
    lambda: assets.parse_database_asset(b"---", invalid),
    lambda: assets.database_assets({"barman": invalid}, database["images"], quiet=True),
):
    try:
        operation()
    except DownloadError as error:
        assert error.failure is Failure.DATABASE_DOCUMENT
    else:
        raise AssertionError("Installed database API accepted an empty document")
chart, crds, documents = cases["expected"]
assert assets.workflow_crd_names() == tuple(sorted(assets.compat.CRDS))
assert assets.validate_selection(workflows) == workflows
assets.validate_manifest(Path("workflows.yaml").read_bytes(), workflows)
assert assets.shared_argo_apis(cases["shared"], workflows=False) == cases["shared"][:-1]
for pin, expected, parse in (
    (database["assets"]["barman"], documents["barman"], assets.parse_database_asset),
    (argo["argocd"], cases["argo"]["argocd"], assets.parse_delegated_asset),
):
    (data,) = assets.fetch_assets([(pin["url"], pin["sha256"])], limit=65536)
    assert parse(data, pin) == expected

for call, expected, pin in (
    (lambda: assets.network_assets(network["cilium"], network["gateway"], network["ciliumCRDs"]),
     (bytes.fromhex(chart), crds), network["cilium"]),
    (lambda: assets.database_assets(database["assets"], database["images"]),
     documents, database["assets"]["cnpg"]),
    (lambda: assets.delegated_argo_assets(argo),
     cases["argo"], argo["argocd"]),
    (lambda: assets.download_manifest(workflows),
     Path("workflows.yaml").read_bytes(), workflows),
):
    assert call() == expected
    pin["sha256"] = "0" * 64
    try:
        call()
    except DownloadError as error:
        assert error.failure is Failure.DIGEST
    else:
        raise AssertionError("Installed asset API accepted a changed digest")
assert not {"scripts", "harness", "src", "tests"}.intersection(sys.modules)
"""


def stage_asset_cases(directory: Path) -> None:
    """Prepare the legacy fixture inputs for a caller with only the wheel installed."""
    from scripts.capabilities.argo_workflows import cli as workflows
    from scripts.capabilities.database import assets as database
    from scripts.capabilities.delegated_argo import config as argo
    from scripts.capabilities.network import assets as network
    from tests.test_delegated_argo import fixture_assets

    net = network.selection()
    db = database.selection()
    delegated = argo.selection()
    selected = workflows.load_selection()
    _, chart, crds = asset_http.stage_network(directory, net, network.GATEWAY_CRDS)
    _, documents = asset_http.stage_database(directory, db)
    resources = asset_http.workflow_resources(workflows.CRDS)
    manifest = "\n---\n".join(map(json.dumps, resources)).encode()
    (directory / "workflows.yaml").write_bytes(manifest)
    asset_http.stage(directory, selected, manifest)
    expected = {}
    for name, asset in delegated.items():
        # Both routes can pin the same Workflows URL.
        if asset["url"] == selected["url"]:
            expected[name] = resources
            asset_http.stage(directory, asset, manifest)
        else:
            document = {"kind": "ConfigMap", "name": name}
            expected[name] = [document]
            asset_http.stage(directory, asset, json.dumps(document).encode())
    invalid = {"url": "https://raw.githubusercontent.com/example/repo/v1/empty.yaml"}
    asset_http.stage(directory, invalid, b"---")
    cases = {
        "shared": fixture_assets()["argocd-apis"],
        "invalidDatabase": invalid,
        "inputs": [net, db, delegated, selected],
        "expected": [chart.hex(), crds, documents],
        "argo": expected,
    }
    (directory / "assets.json").write_text(json.dumps(cases), encoding="utf-8")


REVIEWED_PROBE = """
import json
import sys
from pathlib import Path

from k8s_infrastructure_provider import assets as installed

checkout = Path(sys.argv[1])
sys.path.insert(0, str(checkout))
from src.k8s_infrastructure_provider import assets as legacy
from scripts.kube import objects, quantities
from scripts import local_kind, bootstrap_failure, process_tree
from src.k8s_infrastructure_provider import runtime, quantity
from k8s_infrastructure_provider import runtime as other_runtime
from scripts.providers.local_kind import perfeng
from k8s_infrastructure_provider import LocalKind
from k8s_infrastructure_provider.perfeng import Lifecycle
from scripts import argocd_status
from k8s_infrastructure_provider import rollout
from scripts import argocd
from k8s_infrastructure_provider import argo_cd
from src.k8s_infrastructure_provider import argo_cd as selected
assert type(argocd.execute.__self__) is selected.Bootstrap is not argo_cd.Bootstrap
assert type(argocd_status.wait_for_argocd.__self__) is selected.Controllers is not argo_cd.Controllers
assert argocd_status.workload_summary is not rollout.workload_summary
assert Path(argocd_status.workload_summary.__code__.co_filename) == checkout / "src/k8s_infrastructure_provider/rollout/_summary.py"
assert perfeng.LocalKind is not LocalKind
assert Path(perfeng.LocalKind.clusters.__code__.co_filename) == checkout / "src/k8s_infrastructure_provider/_local_kind.py"
from scripts import iac_pilot, iac_pilot_runtime, iac_pilot_state
from k8s_infrastructure_provider import pilot as installed_pilot
from src.k8s_infrastructure_provider import pilot as reviewed_pilot
assert iac_pilot.pilot.main is reviewed_pilot.main is not installed_pilot.main
assert iac_pilot_runtime.Runtime.inspect is reviewed_pilot.compat.Runtime.inspect
assert iac_pilot_state.Target is reviewed_pilot.compat.Target
assert Path(iac_pilot.pilot.main.__code__.co_filename) == checkout / "src/k8s_infrastructure_provider/pilot/_lifecycle.py"
assert perfeng.Lifecycle is not Lifecycle
assert Path(perfeng.execute.__func__.__code__.co_filename) == checkout / "src/k8s_infrastructure_provider/perfeng/_lifecycle.py"
assert Path(perfeng.run.__call__.__code__.co_filename) == checkout / "src/k8s_infrastructure_provider/runtime/_runner.py"
assert quantity is quantities.quantity
assert local_kind.CommandFailure is runtime.CommandFailure is bootstrap_failure.CommandFailure
assert runtime.CommandFailure is not other_runtime.CommandFailure
assert process_tree.terminate is runtime.terminate
from k8s_infrastructure_provider import contains as installed_contains
from k8s_infrastructure_provider.sources import source_paths, archive_errors
from k8s_infrastructure_qualification import assert_job_completed as installed_assertion
from src.k8s_infrastructure_qualification import assert_job_completed as reviewed_assertion
assert reviewed_assertion is not installed_assertion
assert Path(reviewed_assertion.__code__.co_filename) == checkout / "src/k8s_infrastructure_qualification/_jobs.py"
assert Path("src/k8s_infrastructure_provider/_objects.py") in set(source_paths(checkout))
assert archive_errors(checkout, b"")

assert objects.contains is not installed_contains
assert Path(objects.contains.__code__.co_filename) == checkout / "src/k8s_infrastructure_provider/_objects.py"
assert objects.contains({"x": 1}, {"x": 1, "y": 2})
from scripts.capabilities.network import assets

assert Path(installed.fetch_assets.__code__.co_filename).is_relative_to(Path(sys.argv[2]))
assert Path(legacy.fetch_assets.__code__.co_filename) == (
    checkout / "src/k8s_infrastructure_provider/assets/_transport.py"
)
assert legacy.fetch_assets([], limit=24) == [b"reviewed revision"]
assert installed.fetch_assets([], limit=24) == []
assert assets.network_assets is legacy.network_assets
assert assets.compat is legacy.compat
assert assets.compat is not installed.compat
assert assets.validate_network_pins is legacy.validate_network_pins
assert assets.validate_network_pins is not installed.validate_network_pins
from unittest.mock import patch
from scripts import delegated_argo_qualification, network_runtime
from scripts.capabilities.delegated_argo import qualification
from scripts.capabilities.delegated_argo.config import Delegation
from scripts.capabilities.network import runtime as network
from scripts.providers.local_kind import runtime
from scripts.providers.local_kind.profile import Target
from k8s_infrastructure_provider import Readiness as installed_readiness

assert delegated_argo_qualification is qualification
assert network_runtime is network
assert qualification.Readiness is network.Readiness
assert qualification.Readiness is not installed_readiness
assert Path(network.Readiness.workflow.__code__.co_filename) == (
    checkout / "src/k8s_infrastructure_provider/_readiness.py"
)
target = Target("sample", "local-engine", Path.cwd(), "isolated-argo-local")
delegation = Delegation("sample", ("sample-apps",), (qualification.FIXTURE,))
with patch.object(runtime, "run", side_effect=["uid||Succeeded", "uid||Error", ""]) as run:
    qualification.wait_workflow(target, delegation)
    try:
        qualification.wait_workflow(target, delegation)
    except ValueError as exc:
        assert "Error" in str(exc)
    else:
        raise AssertionError("Reviewed readiness accepted terminal failure")
    network.wait_controller(target, {"kind": "Deployment", "metadata": {"name": "operator"}})
    assert run.call_args.args[0][-4:] == ["rollout", "status", "deployment/operator", "--timeout=300s"]


release = json.loads(Path("database.json").read_text())
pin = {"kind-storage": release["assets"]["kind-storage"]}
cnpg = release["assets"]["cnpg"]
assert legacy.verify_publisher_pin(cnpg) == installed.verify_publisher_pin(cnpg)
proof = checkout / "src/k8s_infrastructure_provider/assets/cnpg-1.30.1.sig"
proof.unlink()
try:
    legacy.verify_publisher_pin(cnpg)
except legacy.DownloadError as error:
    assert error.failure is legacy.Failure.SIGNATURE
else:
    raise AssertionError("Installed proof masked missing reviewed signature")
assert installed.verify_publisher_pin(cnpg) == "cloudnative-pg/cloudnative-pg"
expected = installed.database_assets(pin, release["images"], quiet=True)
assert legacy.database_assets(pin, release["images"], quiet=True) == expected
import yaml
groups = yaml.safe_load(Path("controllers.yaml").read_text())
params = dict(release=release, consumer="probe", minimal=True)
assert legacy.render_database(groups, **params) == installed.render_database(groups, **params)
inputs = list(yaml.safe_load_all(Path("argo-workflows.yaml").read_text()))
argo = dict(consumer="probe", namespace="probe-workflow-system", workflows=True, minimal=True)
assert legacy.render_argo_controllers(inputs, **argo) == installed.render_argo_controllers(inputs, **argo)
base = checkout / "src/k8s_infrastructure_provider/assets/argo/base/kustomization.yaml"
reviewed = base.read_text()
for old, changed in (("metadata.namespace", "data.managed"), ("templateReferencing: Secure", "templateReferencing: Strict")):
    base.write_text(reviewed.replace(old, changed))
    try:
        legacy.render_argo_controllers(inputs, **argo)
    except ValueError as error:
        assert "Argo" in str(error)
    else:
        raise AssertionError("Changed subject or Workflow restrictions were accepted")
base.write_text(reviewed)
profile = checkout / "src/k8s_infrastructure_provider/assets/argo/minimal.yaml"
profile.write_text(profile.read_text().replace("Recreate", "RollingUpdate"))
for failure in (ValueError, FileNotFoundError):
    try:
        legacy.render_argo_controllers(inputs, **argo)
    except failure as error:
        if failure is ValueError:
            assert "Rendered Argo" in str(error)
    else:
        raise AssertionError("Installed Argo masked changed or absent staged data")
    profile.unlink(missing_ok=True)
overlay = checkout / "src/k8s_infrastructure_provider/assets/database/minimal.yaml"
original = overlay.read_text()
for change in (original.replace("[base]", "[https://example.invalid/remote]"),
               original + "generators: [plugin.yaml]"):
    overlay.write_text(change)
    try:
        legacy.render_database(groups, **params)
    except ValueError as error:
        assert "local input" in str(error)
    else:
        raise AssertionError("Unexpected Kustomize load path accepted")
overlay.unlink()
try:
    legacy.render_database(groups, **params)
except FileNotFoundError:
    pass
else:
    raise AssertionError("Installed overlay masked missing staged data")
resource = checkout / "src/k8s_infrastructure_provider/assets/kind-storage.yaml"
resource.write_bytes(resource.read_bytes() + b"---\\nkind: Deployment\\n")
for failure in (ValueError, FileNotFoundError):
    try:
        legacy.database_assets(pin, release["images"], quiet=True)
    except failure as error:
        if failure is ValueError:
            assert "SHA-256" in str(error)
    else:
        raise AssertionError("Installed data masked invalid reviewed storage")
    resource.unlink(missing_ok=True)
assert installed.database_assets(pin, release["images"], quiet=True) == expected
"""


DELEGATED_REPLAY = """
import sys, unittest
from unittest.mock import patch
from k8s_infrastructure_provider import delegated_argo as installed, isolated
from k8s_infrastructure_qualification import delegated_argo as qualification
sys.path.insert(0,sys.argv.pop(1))
from scripts import delegated_argo, delegated_argo_qualification, delegated_argo_runtime
from tests import test_delegated_authority as authority, test_delegated_probes as probes
assert type(delegated_argo.main.__self__) is authority.provider.Command is not installed.Command
assert type(delegated_argo_runtime.operations) is authority.provider.Authority is not installed.Authority
assert type(delegated_argo_qualification.operations) is probes.probes.Qualification is not qualification.Qualification
def exercise():
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(module)
                               for module in (authority, probes))
    assert unittest.TextTestRunner().run(suite).wasSuccessful()
exercise()
with patch.multiple(authority, provider=installed, Target=isolated.Target), patch.multiple(
        probes, provider=installed, probes=qualification):
    exercise()
"""

CONFIGURATION_REPLAY = f"""
import sys, unittest
from unittest.mock import patch

def offline(event, args):
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.system")):
        raise AssertionError(event)
sys.addaudithook(offline)
from k8s_infrastructure_provider import configuration as installed
from pathlib import Path
from importlib.util import find_spec
assert all(find_spec(name) is None for name in ("scripts", "harness", "src"))
summary = installed.validate(Path(sys.argv[1]), node_image={NODE_IMAGE!r})
sys.path.insert(0,sys.argv.pop(1))
from tests import test_configuration as cases
assert summary == cases.SUCCESS
assert cases.configuration_check.validate is cases.configuration.validate is not installed.validate
with patch.object(cases, "configuration", installed):
    suite = unittest.defaultTestLoader.loadTestsFromModule(cases)
    assert unittest.TextTestRunner().run(suite).wasSuccessful()
"""

DATABASE_REPLAY = """
import sys, unittest
from unittest.mock import patch
from k8s_infrastructure_provider import database as installed, isolated
from k8s_infrastructure_qualification import database as probes
sys.path.insert(0,sys.argv.pop(1))
from scripts import database, database_runtime, database_assets, database_policy, database_qualification
from tests import test_database_provider as provider, test_database_persistence as persistence
from tests import test_registered_database as checkout
from scripts.providers.local_kind import registered_database as legacy
assert type(legacy.provider) is checkout.provider.Checkout is not installed.Checkout
assert type(legacy.operations) is checkout.qualification.Checkout is not probes.Checkout
for bound, name in [(database.main.__self__, "Command"), (database_runtime.operations, "Database"),
                    (database_assets.operations, "Assets"), (database_policy.operations, "Policy")]:
    assert type(bound) is getattr(provider.provider, name) is not getattr(installed, name)
assert type(database_qualification.operations) is persistence.evidence.Qualification is not probes.Qualification
assert type(database_qualification.probes) is persistence.evidence.Probes is not probes.Probes
def exercise():
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(module)
                               for module in (provider, persistence, checkout))
    assert unittest.TextTestRunner().run(suite).wasSuccessful()
exercise()
with patch.multiple(provider, provider=installed, Target=isolated.Target), patch.object(persistence, "evidence", probes), patch.multiple(checkout, provider=installed, qualification=probes, Target=isolated.Target):
    exercise()
"""

NETWORK_REPLAY = """
import sys, unittest
from unittest.mock import patch
from k8s_infrastructure_provider import network, isolated
from k8s_infrastructure_qualification import network as probes
sys.path.insert(0,sys.argv.pop(1))
from scripts import network as entry, network_runtime, network_assets, network_qualification, network_tls
from tests import test_network_operations as operations, test_network_render as render
assert type(entry.main.__self__) is operations.provider.Command is not network.Command
assert type(network_runtime.operations) is operations.provider.Network is not network.Network
assert type(network_assets.operations) is operations.provider.Assets is not network.Assets
assert type(network_qualification.operations) is operations.evidence.Qualification is not probes.Qualification
assert network_tls is operations.evidence.tls is not probes.tls
for module in (operations, render):
    for provider, evidence, target in [(module.provider,module.evidence,module.Target),(network,probes,isolated.Target)]:
        with patch.multiple(module,provider=provider,evidence=evidence,Target=target):
            suite=unittest.defaultTestLoader.loadTestsFromModule(module)
            assert unittest.TextTestRunner().run(suite).wasSuccessful()
"""

TRANSITION_REPLAY = """
import sys, unittest
from pathlib import Path
from unittest.mock import patch
from k8s_infrastructure_provider import transition as installed
from k8s_infrastructure_qualification import transition as probes
root=sys.argv.pop(1)
sys.path[:0]=[root,str(Path(root)/"tests")]
from src.k8s_infrastructure_provider import transition as selected
from src.k8s_infrastructure_qualification import transition as evidence
from scripts import consumer_transition as cli, consumer_transition_drill as drill
from scripts import profile_transition_model as model, profile_transition_private as private
import test_profile_transition as fixtures, test_profile_transition_shell as shell
import test_transition_drill as checks, test_minimal_profile as minimal
assert type(cli.operations) is selected.Command is not installed.Command
assert type(drill.operations) is evidence.Drill is not probes.Drill

def exercise():
    suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(module)
        for module in (fixtures,shell,checks,minimal))
    assert unittest.TextTestRunner().run(suite).wasSuccessful()
"""

INSTALLED_TRANSITION = """
review=installed.Review(model.profiles)
journal=installed.Journal(review)
files=installed.NodeFiles(private.capacity)
operation=installed.Transition(journal, files)
command=installed.Command(operation)
proof=probes.Drill(command)
with (patch.multiple(fixtures,model=review,store=journal,private=files,transition=operation,cli=command),
      patch.multiple(checks,drill=proof,model=review,store=journal,transition=operation),
      patch.object(shell,"private",files),
      patch.multiple(minimal,cli=command,model=review,store=journal,transition=operation)):
    exercise()
"""

CAPACITY_REPLAY = """
import sys, unittest
from unittest.mock import patch
from k8s_infrastructure_provider import capacity as installed
from k8s_infrastructure_qualification import capacity as probes
sys.path.insert(0, sys.argv.pop(1))
from src.k8s_infrastructure_provider import capacity as selected
from src.k8s_infrastructure_qualification import capacity as evidence
from scripts import consumer_capacity as legacy, capacity_qualification as scheduler, node_capacity
from tests import test_node_capacity as repair, test_capacity_qualification as proof
assert type(legacy.operations) is selected.Repair is not installed.Repair
assert type(scheduler.operations) is evidence.Qualification is not probes.Qualification
assert node_capacity.envelope is selected.policy.envelope is not installed.policy.envelope

def exercise():
    loader=unittest.defaultTestLoader
    suite=unittest.TestSuite(loader.loadTestsFromTestCase(case) for case in (
        repair.CapacityPolicyTests, repair.CapacityExecutionTests, repair.CapacityShellTests,
        proof.CapacityQualificationTests))
    assert unittest.TextTestRunner().run(suite).wasSuccessful()

exercise()
operations=installed.Repair(legacy.lifecycle)
qualification=probes.Qualification(operations,scheduler.selection,scheduler.LABEL)
command=installed.Command(operations, qualification.preview, qualification.qualify)
with patch.multiple(repair,capacity=operations,main=command.main,
        **{key:getattr(installed.policy,key) for key in ("quantity","envelope","verify_allocatable","pod_requests","kubelet_configuration")}), patch.multiple(
        proof,capacity=command,qualification=qualification):
    exercise()
"""

ISOLATED_REPLAY = """
import sys, unittest
from unittest.mock import patch
from k8s_infrastructure_provider import isolated as installed
sys.path.insert(0, sys.argv.pop(1))
from src.k8s_infrastructure_provider import isolated as selected
from scripts import consumer_kind, consumer_profile, consumer_lifecycle, consumer_runtime, consumer_state
from tests import test_isolated_removal as removal, test_consumer_kind as consumer, test_isolated_provider as public
for adapter, name in [(consumer_kind, "Provider"), (consumer_profile, "Profiles"),
                      (consumer_lifecycle, "Lifecycle"), (consumer_runtime, "Runtime"), (consumer_state, "State")]:
    assert type(adapter.operations) is getattr(selected, name) is not getattr(installed, name)
assert consumer_profile.Target is selected.Target is not installed.Target
loader = unittest.defaultTestLoader
def exercise():
    suite = unittest.TestSuite(loader.loadTestsFromModule(m) for m in (consumer, removal, public))
    assert unittest.TextTestRunner().run(suite).wasSuccessful()

exercise()
old = consumer_lifecycle.operations
source = old.profiles
profiles = installed.Profiles(source.root, source.image, source.capacity, source.kubeadm)
runner = consumer_runtime.commands
assert type(runner) is selected.Commands is not installed.Commands
commands = installed.Commands(runner.run, runner.failure, runner.timeout)
runtime = installed.Runtime(profiles, commands.command)
state = installed.State(profiles, old.state.reject_pending)
lifecycle = installed.Lifecycle(profiles, runtime, state, old.configure, old.listener, old.install)
provider = installed.Provider(lifecycle)
shared = dict(Target=installed.Target, lifecycle=lifecycle, runtime=runtime, state=state)
with patch.multiple(consumer, **shared, main=provider.main, load_profile=profiles.load_profile,
                    identity=profiles.identity, configuration=profiles.configuration), (
     patch.multiple(removal, **shared, consumer_kind=provider)), patch.object(public, "isolated", installed):
    exercise()
"""

BOUNDED_REPLAY = """
import sys, unittest
from k8s_infrastructure_provider import bounded_docker as installed
sys.path.insert(0, sys.argv.pop(1))
from src.k8s_infrastructure_provider import bounded_docker as selected
from scripts.providers.local_kind.minimal_demo import docker as adapter
from tests import test_bounded_creation as replay
from tests.test_bounded_bootstrap import DockerProtocolTests
assert adapter.create_node is selected.create_node is not installed.create_node

class Installed(replay.CreationTests):
    create = staticmethod(installed.create_node)

loader = unittest.defaultTestLoader
suite = unittest.TestSuite([loader.loadTestsFromTestCase(Installed), loader.loadTestsFromModule(replay)])
suite.addTest(DockerProtocolTests("test_private_executable_preserves_docker_streams_and_context_without_global_install"))
assert unittest.TextTestRunner().run(suite).wasSuccessful()
"""

COLD_REPLAY = """
import io, os, subprocess, sys, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from k8s_infrastructure_provider import cold_start as installed, isolated
root = Path(sys.argv.pop(1))
sys.path.insert(0,str(root))
from src.k8s_infrastructure_provider import cold_start as selected
from scripts import minimal_bootstrap as cli, bounded_docker as worker, minimal_foundation
from scripts.providers.local_kind.minimal_demo import preparation
from tests import test_minimal_preparation as fixtures, test_bounded_bootstrap as docker_tests
assert type(cli.operations) is selected.Bootstrap is not installed.Bootstrap
assert type(worker.operations) is selected.DockerAdapter is not installed.DockerAdapter
assert type(preparation.operations) is selected.Preparation is not installed.Preparation
assert minimal_foundation.kubeadm_configuration is selected.kubeadm_configuration
old = cli.operations.lifecycle
source = old.profiles
profiles = isolated.Profiles(root, source.image, source.capacity, installed.kubeadm_configuration)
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
    return code,stream.getvalue()
args = ["--consumer","qual-demo","--docker-context","default","--state-root",str(Path.cwd())]
for action, code in [(["source-digest"],0),(["qualify",*args],0),(["down",*args],0),
                     (["create",*args,"--execute"],1),(["prepare"],1),(["stage-images"],1)]:
    result = capture(command.main,action)
    assert result == capture(cli.main,action) and result[0]==code, result
case = fixtures.PreparationTests("test_preview_uses_the_reviewed_checkout_and_leaves_attempts_untouched")
with patch.object(fixtures, "minimal_bootstrap",command):
    case.debug()
from tests.test_minimal_bootstrap import CreationTests
from scripts.providers.local_kind import profile
def exercise():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CreationTests)
    result = unittest.TextTestRunner().run(suite)
    assert result.wasSuccessful() and not result.skipped
exercise()
with patch.object(cli,"create",provider.create), patch.multiple(cli,operations=provider,qualify=provider.qualify,
                    down=provider.down,source_digest=provider.source_digest,compat=installed.compat,
                    host=installed.compat.bootstrap.host), patch.object(worker,"operations",adapter), (
     patch.object(profile,"Target",isolated.Target)):
    exercise()
for prepare in (worker.prepare, adapter.prepare):
    with patch.object(worker,"prepare",prepare):
        docker_tests.DockerProtocolTests("test_private_executable_preserves_docker_streams_and_context_without_global_install").debug()
# The generated process must fail before even a read-only Docker observation
# when its reviewed worker is missing, despite the competing installed wheel.
with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp) / "worker"
    target = isolated.Target("qual-demo","default",Path(tmp),"minimal-demo")
    with patch.object(worker.shutil,"which",return_value="/bin/true"):
        overlay = adapter.prepare(target,"attempt",directory)
    try:
        nested.unlink()
        result = subprocess.run([directory / "docker","version"],env=os.environ | overlay,
                                capture_output=True, timeout=10)
        assert result.returncode and b"_docker" in result.stderr, result
    finally:
        nested.write_bytes(original)
from tests import test_minimal_staging as staging
from scripts.providers.local_kind.minimal_demo import image_staging as adapter_stage
from src.k8s_infrastructure_provider import image_staging as reviewed
from k8s_infrastructure_provider import image_staging as images, runtime as native
assert type(adapter_stage.operations) is reviewed.Staging is not images.Staging
nested = root / "src/k8s_infrastructure_provider/image_staging/_policy.py"
original = nested.read_bytes()
try:
    nested.write_bytes(original + b"# changed")
    assert provider.source_digest() == cli.source_digest() != digest
finally:
    nested.write_bytes(original)
def replay_staging():
    suite = unittest.TestSuite(staging.ReviewedImageStagingTests(name) for name in (
        "test_preview_binds_exact_attempt_and_requires_its_digest",
        "test_refuses_mutable_image_without_provider_access_or_attempt_writes",
        "test_existing_cache_reports_actual_digests_without_pulling",
        "test_interruption_preserves_evidence_and_blocks_new_pulls_until_safe",
        "test_unidentified_cache_entry_cannot_authorize_pull",
    ))
    result = unittest.TextTestRunner().run(suite)
    assert result.wasSuccessful() and not result.skipped
replay_staging()
catalog = images.Catalog(root,refuse,refuse)
operation = images.Staging(provider,catalog,isolated.compat.deadline)
with patch.multiple(staging, minimal_bootstrap=installed.Command(provider,operation.stage_images),
                    native_runtime=native, host=installed.compat.bootstrap.host), (
     patch.object(staging.bootstrap,"operations",provider)), (
     patch.object(commands,"run",lambda *a,**kw: staging.runtime.run(*a,**kw))):
    replay_staging()
from tests import test_resource_peaks as peak_tests
from scripts import resource_peaks as peak_cli, peak_observation as observations
from src.k8s_infrastructure_provider import resource_peaks as selected_peaks
from k8s_infrastructure_provider import resource_peaks as peaks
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
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(case)
        for case in (peak_tests.OfflineCliTests, peak_tests.CollectionTests, peak_tests.KernelCountersTests))
    result = unittest.TextTestRunner().run(suite)
    assert result.wasSuccessful() and not result.skipped
replay_peaks()
sampler = peaks.Sampler(provider)
with patch.multiple(peak_cli,main=peaks.Command(sampler).main, sampler=sampler,
                    collect=sampler.collect, compat=peaks.compat,
                    read_cgroup=peaks.compat.native.read_cgroup):
    replay_peaks()
"""

STORAGE_REPLAY = """
import sys, unittest
from k8s_infrastructure_qualification import assert_job_completed as installed
sys.path.insert(0, sys.argv.pop(1))
from src.k8s_infrastructure_qualification import assert_job_completed as selected
from scripts.providers.local_kind import registered_qualification as adapter
from tests.test_registered_qualification import RegisteredQualificationTests

assert adapter.assert_job_completed is selected is not installed
suite = unittest.TestSuite([RegisteredQualificationTests("test_shared_storage_preserves_fixture_identity_and_cleanup_policy")])
assert unittest.TextTestRunner().run(suite).wasSuccessful()
"""

AUDIT_REPLAY = """
import sys, unittest
from k8s_infrastructure_qualification import registered_audit as installed
sys.path.insert(0,sys.argv.pop(1))
from src.k8s_infrastructure_qualification import registered_audit as selected
from scripts.providers.local_kind import registered_audit as adapter
from tests import test_registered_audit as legacy, test_audit_witness as witness

assert adapter.verify_capture is selected.verify_capture is not installed.verify_capture
assert adapter.collect.func is selected.collect is not installed.collect
assert adapter.qualify.__func__ is selected.Witness.qualify is not installed.Witness.qualify
assert adapter._read_range.__func__ is selected.NativeSource.read_range
class Installed(witness.WitnessTest):
    api = installed

loader = unittest.defaultTestLoader
suite = unittest.TestSuite([loader.loadTestsFromTestCase(Installed),
                            loader.loadTestsFromModule(witness), loader.loadTestsFromModule(legacy)])
assert unittest.TextTestRunner().run(suite).wasSuccessful()
"""

ADMISSION_REPLAY = """
import sys, unittest
from pathlib import Path
from unittest.mock import patch
from k8s_infrastructure_provider import host_admission as installed
root = Path(sys.argv.pop(1))
sys.path.insert(0, str(root))
from scripts import host_admission, host_observation, host_admission_cli
from src.k8s_infrastructure_provider import host_admission as selected
from tests import test_host_policy as policy, test_host_observer as observer, test_host_admission as legacy

assert host_admission.evaluate is selected.evaluate is not installed.evaluate
assert host_observation.host_id is selected.host_id is not installed.host_id
assert host_admission_cli.main is selected.main is not installed.main
assert installed.source_digest() == selected.source_digest()
with patch("platform.system", return_value="Linux"), patch.object(Path, "read_text", return_value="fixture"):
    assert installed.host_id() == selected.host_id() == host_admission.digest("fixture")

class Policy(policy.PolicyTests):
    api = installed

class Observer(observer.ObserverTests):
    api = installed

class Linux(observer.LinuxTests):
    api = installed

loader = unittest.defaultTestLoader
tests = unittest.TestSuite(loader.loadTestsFromTestCase(case) for case in (Policy, Observer, Linux))
assert tests.countTestCases() > 0
for module in (policy, observer, legacy):
    tests.addTests(loader.loadTestsFromModule(module))
result = unittest.TextTestRunner().run(tests)
assert result.wasSuccessful() and not result.skipped
"""

WORKFLOWS_REPLAY = """
import sys, unittest
from pathlib import Path
from k8s_infrastructure_provider import argo_workflows, assets
root = Path(sys.argv.pop(1))
sys.path.insert(0, str(root))
from scripts import workflows
from tests import test_workflows_provider as suite, test_workflows as legacy

assert type(workflows.main.__self__) is suite.Workflows is not argo_workflows.Workflows
assert workflows.download_manifest is suite.assets.download_manifest is not assets.download_manifest

class Installed(suite.WorkflowsTests):
    api = argo_workflows.Workflows
    transport = assets

tests = unittest.defaultTestLoader.loadTestsFromTestCase(Installed)
assert tests.countTestCases() > 0
for module in (suite, legacy):
    tests.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
result = unittest.TextTestRunner().run(tests)
assert result.wasSuccessful() and not result.skipped
"""

METRICS_REPLAY = """
import sys, unittest
from pathlib import Path
from k8s_infrastructure_provider import resource_metrics as installed
root = Path(sys.argv.pop(1))
sys.path.insert(0,str(root))
from scripts import resource_metrics, metrics_chart
from src.k8s_infrastructure_provider import resource_metrics as selected
from tests import test_metrics_provider as suite, test_resource_metrics as legacy

assert type(resource_metrics.main.__self__) is selected.Metrics is not installed.Metrics
assert metrics_chart.validate.func is selected.verify_chart is not installed.verify_chart
assert installed.verify_chart(root) == metrics_chart.validate()

class Installed(suite.MetricsTests):
    api = installed.Metrics

tests = unittest.defaultTestLoader.loadTestsFromTestCase(Installed)
assert tests.countTestCases() > 0
for module in (suite, legacy):
    tests.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
result = unittest.TextTestRunner().run(tests)
assert result.wasSuccessful() and not result.skipped
"""

ARGO_CD_REPLAY = """
import sys, unittest
from k8s_infrastructure_provider import argo_cd
sys.path.insert(0,sys.argv.pop(1))
from tests import test_argocd_provider as suite

class Installed(suite.ProviderTests):
    bootstrap_type = argo_cd.Bootstrap
    controller_type = argo_cd.Controllers

tests = unittest.defaultTestLoader.loadTestsFromTestCase(Installed)
assert tests.countTestCases() > 0
tests.addTests(unittest.defaultTestLoader.loadTestsFromModule(suite))
result = unittest.TextTestRunner().run(tests)
assert result.wasSuccessful() and not result.skipped
"""

PILOT_REPLAY = """
import sys, unittest
from pathlib import Path
from k8s_infrastructure_provider import pilot
root = Path(sys.argv.pop(1))
sys.path.insert(0,str(root))
from scripts import argocd,local_kind
from tests import test_iac_pilot as suite

class Installed(suite.PilotLifecycleTests):
    runtime_type = pilot.compat.Runtime

    def entry(self,argv):
        return pilot.main(argv,provider=root,argo=argocd,runner=local_kind.run)

# The staged launcher and installed API use the same historical plan and interruption cases.
tests = unittest.defaultTestLoader.loadTestsFromModule(suite)
installed = unittest.defaultTestLoader.loadTestsFromTestCase(Installed)
assert installed.countTestCases() > 0
tests.addTests(installed)
result = unittest.TextTestRunner().run(tests)
assert result.wasSuccessful() and not result.skipped
"""

INSTALLED_PERFENG = """
import sys
from pathlib import Path
from k8s_infrastructure_provider.perfeng import Lifecycle
from k8s_infrastructure_provider.runtime import CommandRunner

provider = sys.argv.pop(1)
sys.path.insert(0, provider)
from scripts.local_kind import NAME, NODE_IMAGE, COMMAND_TIMEOUT, ACTIONS
target = Lifecycle(Path(provider), NAME, NODE_IMAGE, CommandRunner(COMMAND_TIMEOUT))
raise SystemExit(target.main(actions=ACTIONS))
"""

MISSING_REVIEWED_PROBE = """
import sys

from k8s_infrastructure_provider.assets import fetch_assets

assert fetch_assets([], limit=24) == []
sys.path.insert(0, sys.argv[1])
from importlib import import_module

modules = ("scripts.capabilities.network.runtime", "scripts.capabilities.delegated_argo.qualification")
if ".transition." in sys.argv[2]:
    from k8s_infrastructure_provider import transition
    from k8s_infrastructure_qualification import transition as drill
    modules = ("scripts.consumer_transition_drill",) if "qualification" in sys.argv[2] else ("scripts.consumer_transition",)
if ".capacity." in sys.argv[2]:
    from k8s_infrastructure_provider import capacity
    from k8s_infrastructure_qualification import capacity as scheduler
    modules = ("scripts.capacity_qualification",) if "qualification" in sys.argv[2] else ("scripts.consumer_capacity",)
if ".configuration." in sys.argv[2]:
    from k8s_infrastructure_provider import configuration
    modules = ("scripts.configuration_check",)
if sys.argv[2].endswith("._jobs"):
    from k8s_infrastructure_qualification import assert_job_completed
    modules = ("scripts.providers.local_kind.registered_qualification",)
if ".delegated_argo." in sys.argv[2]:
    from k8s_infrastructure_provider import delegated_argo
    from k8s_infrastructure_qualification import delegated_argo as workflow
    modules = ("scripts.delegated_argo",)
if ".database." in sys.argv[2]:
    from k8s_infrastructure_provider import database
    from k8s_infrastructure_qualification import database as persistence
    modules = ("scripts.providers.local_kind.registered_database",) if sys.argv[2].endswith("._checkout") else ("scripts.database",)
if ".network." in sys.argv[2]:
    from k8s_infrastructure_provider import network
    from k8s_infrastructure_qualification import network as probes
    modules = ("scripts.network",)
if ".isolated." in sys.argv[2]:
    from k8s_infrastructure_provider import isolated
    modules = ("scripts.consumer_kind",)
if ".resource_peaks." in sys.argv[2]:
    from k8s_infrastructure_provider import resource_peaks
    modules = ("scripts.resource_peaks","scripts.peak_observation")
if ".image_staging." in sys.argv[2]:
    from k8s_infrastructure_provider import image_staging
    modules = ("scripts.providers.local_kind.minimal_demo.image_staging",
               "scripts.providers.local_kind.minimal_demo.image_catalog")
if ".cold_start." in sys.argv[2]:
    from k8s_infrastructure_provider import cold_start
    modules = ("scripts.minimal_bootstrap", "scripts.bounded_docker")
if ".bounded_docker." in sys.argv[2]:
    from k8s_infrastructure_provider import bounded_docker
    modules = ("scripts.bounded_docker",)
if ".registered_audit." in sys.argv[2]:
    from k8s_infrastructure_qualification import registered_audit
    modules = ("scripts.providers.local_kind.registered_audit",)
if ".rollout." in sys.argv[2]:
    modules = ("scripts.argocd", "scripts.argocd_status")
if ".perfeng." in sys.argv[2] or sys.argv[2].endswith("._runner"):
    modules = ("scripts.providers.local_kind.perfeng",)
if ".host_admission." in sys.argv[2]:
    modules = ("scripts.host_admission", "scripts.host_admission_cli", "scripts.host_observation")
if sys.argv[2].endswith("._processes"):
    modules += ("scripts.host_observation",)
if ".argo_workflows." in sys.argv[2]:
    modules = ("scripts.workflows",)
elif sys.argv[2].endswith(("._workflows", "._argo", "._transport")):
    modules += ("scripts.workflows",)
if ".resource_metrics." in sys.argv[2]:
    modules = ("scripts.resource_metrics", "scripts.metrics_chart")
if ".argo_cd." in sys.argv[2]:
    modules = ("scripts.argocd", "scripts.argocd_status")
if ".pilot." in sys.argv[2]:
    modules = ("scripts.iac_pilot",)
for module in modules:
    try:
        import_module(module)
    except ModuleNotFoundError as error:
        assert error.name == sys.argv[2], error
    except ImportError as error:
        # A missing package-relative "from . import _compat" reports its parent.
        parent, name = sys.argv[2].rsplit(".", 1)
        assert sys.argv[2] in {"src.k8s_infrastructure_provider.capacity._policy", "src.k8s_infrastructure_provider.isolated._compat",
            "src.k8s_infrastructure_provider.delegated_argo._compat",
            "src.k8s_infrastructure_provider.database._compat",
            "src.k8s_infrastructure_provider.network._compat",
            "src.k8s_infrastructure_provider.network._resources",
            "src.k8s_infrastructure_qualification.network._fixtures",
            "src.k8s_infrastructure_qualification.network._tls",
            "src.k8s_infrastructure_provider.resource_peaks._cli",
            "src.k8s_infrastructure_provider.resource_peaks._compat",
            "src.k8s_infrastructure_provider.resource_peaks._native",
            "src.k8s_infrastructure_provider.image_staging._attempt",
            "src.k8s_infrastructure_provider.cold_start._compat",
            "src.k8s_infrastructure_provider.cold_start._checks",
            "src.k8s_infrastructure_provider.cold_start._docker",
            "src.k8s_infrastructure_provider.cold_start._bootstrap",
            "src.k8s_infrastructure_provider.cold_start._preparation",
            "src.k8s_infrastructure_provider.bounded_docker._compat",
            "src.k8s_infrastructure_provider.resource_metrics._compat",
                                "src.k8s_infrastructure_qualification.registered_audit._compat"} or (
            parent == "src.k8s_infrastructure_provider.host_admission" and name in {"_compat", "_policy", "_observation"}
        ), error
        assert error.name == parent and repr(name) in str(error), error
    else:
        raise AssertionError("Missing reviewed source was accepted")
"""


class InstallablePackageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="infrastructure-package-")))
        self.source = self.root / "source"
        self.source.mkdir()
        for name in PROJECT_FILES:
            shutil.copyfile(ROOT / name, self.source / name)
        # Include competing packages so an overly broad discovery rule
        # can actually put forbidden modules into the inspected wheel.
        for directory in ("src", "scripts", "tests", "harness"):
            shutil.copytree(
                ROOT / directory,
                self.source / directory,
                ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"),
            )
        for directory in ("src/unrelated", "harness", "tests", "scripts"):
            candidate = self.source / directory
            candidate.mkdir(exist_ok=True)
            (candidate / "__init__.py").touch()
            (candidate / "excluded_probe.py").touch()
        self.caller = self.root / "caller"
        self.caller.mkdir()
        shutil.copyfile(SCHEMA, self.caller / "schema.json")
        examples = declaration_examples()
        cases = [("\ufeff " + json.dumps(value) + "\n", None) for value in examples.values()]
        (self.caller / "declarations.json").write_text(
            json.dumps([*cases, *invalid_declarations(examples)]), encoding="utf-8"
        )
        job = {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": "probe", "namespace": "test"},
            "status": {"conditions": [{"type": "Complete", "status": "True"}]},
        }
        shutil.copyfile(
            ROOT / "clusters/local-kind/isolated-network-local/database/releases.json",
            self.caller / "database.json",
        )
        shutil.copyfile(
            ROOT / "tests/fixtures/database-controllers.yaml", self.caller / "controllers.yaml"
        )
        for name in ("argo-argocd.yaml", "argo-workflows.yaml"):
            shutil.copyfile(ROOT / "tests/fixtures" / name, self.caller / name)
        (self.caller / "job.json").write_text(json.dumps(job), encoding="utf-8")

    def command(self, *args: str | Path, cwd: Path, environment: Path) -> None:
        env = os.environ | {
            "UV_OFFLINE": "1",
            "UV_PYTHON_DOWNLOADS": "never",
            "UV_PROJECT_ENVIRONMENT": str(environment),
            "UV_PYTHON": sys.executable,
        }
        result = subprocess.run(
            args, cwd=cwd, env=env, capture_output=True, encoding="utf-8", timeout=60, check=False
        )
        self.assertEqual(result.returncode, 0, f"{args}:\n{result.stdout}\n{result.stderr}")

    def check_install_and_uninstall(self, environment: Path, origin: Path) -> None:
        python = environment / "bin/python"
        # Run the real registration fixture with a competing install in its .venv.
        for cases in (
            (
                "tests.test_kind_just_declaration_preflight",
                "tests.test_kind_just_registry.InstalledRegistrationTests",
            ),
            ("tests.test_kind_just_create",),
            ("tests.test_kind_just_destroy",),
            ("tests.test_kind_just_bootstrap",),
        ):
            self.command(
                python,
                "-I",
                "-B",
                "-c",
                "import sys, unittest, k8s_infrastructure_provider.declarations; "
                "sys.path.append(sys.argv.pop(1)); unittest.main(module=None)",
                ROOT,
                *cases,
                cwd=self.caller,
                environment=environment,
            )
        self.command(
            python, "-I", "-B", "-c", PROBE, origin, cwd=self.caller, environment=environment
        )
        self.command(
            "uv",
            "--no-config",
            "pip",
            "uninstall",
            "--python",
            python,
            "k8s-infrastructure",
            cwd=self.caller,
            environment=environment,
        )
        self.command(
            python,
            "-I",
            "-B",
            "-c",
            "from importlib.util import find_spec; "
            "assert find_spec('k8s_infrastructure_provider') is None; "
            "assert find_spec('k8s_infrastructure_qualification') is None; "
            "assert find_spec('yaml') is not None",
            cwd=self.caller,
            environment=environment,
        )

    def check_checkout_commands(
        self, environment: Path, reviewed: Path, installed_root: Path
    ) -> None:
        """Replay the original entrypoints with a competing provider in this test's venv."""
        for name in (
            "isolated-local/profile.yaml",
            "isolated-argo-local/profile.yaml",
            "isolated-network-local/profile.yaml",
            "isolated-network-full-local/profile.yaml",
            "isolated-network-transition-test-local/profile.yaml",
            "minimal-demo/profile.yaml",
            "minimal-demo/staging-images.yaml",
            "isolated-network-local/cilium-values.yaml",
            "isolated-network-local/releases.json",
            "kind-perfeng-checkout/database.json",
            "isolated-network-local/database/releases.json",
            "isolated-local/addons/argo/releases.json",
            "iac-pilot/rehearsal/probes.yaml",
            "iac-pilot/main.tf",
            "iac-pilot/.terraform.lock.hcl",
            "perfeng-local/cluster-config.yaml",
            "perfeng-local/addons/argocd/kustomization.yaml",
            "perfeng-local/addons/argocd/namespace.yaml",
            "perfeng-local/addons/argocd/redis-pull-policy.yaml",
            "perfeng-local/addons/argo-workflows/release.json",
            "perfeng-local/addons/argo-workflows/namespace.yaml",
        ):
            path = Path("clusters/local-kind") / name
            (reviewed / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, reviewed / path)
        for name in (
            "fixtures/asset_http.py",
            "fixtures/argo-workflows.yaml",
            "test_perfeng_discovery.py",
            "test_iac_pilot.py",
            "test_argocd_diagnostics.py",
            "test_audit_witness.py",
            "test_registered_audit.py",
            "test_registered_qualification.py",
            "test_bounded_bootstrap.py",
            "test_minimal_preparation.py",
            "test_minimal_bootstrap.py",
            "test_minimal_staging.py",
            "test_resource_peaks.py",
            "test_isolated_provider.py",
            "test_consumer_kind.py",
            "test_isolated_removal.py",
            "test_bounded_creation.py",
            "test_host_policy.py",
            "test_host_admission.py",
            "test_host_observer.py",
            "test_workflows.py",
            "test_workflows_provider.py",
            "test_resource_metrics.py",
            "test_metrics_provider.py",
            "test_argocd_provider.py",
            "test_argocd.py",
            "test_argocd_status.py",
            "test_asset_downloads.py",
            "fixtures/argo-argocd.yaml",
            "test_delegated_argo.py",
            "test_delegated_authority.py",
            "test_delegated_probes.py",
            "fixtures/database-controllers.yaml",
            "test_database_provider.py",
            "test_registered_database.py",
            "test_configuration.py",
            "test_profile_transition.py",
            "test_profile_transition_shell.py",
            "test_transition_drill.py",
            "test_minimal_profile.py",
            "test_node_capacity.py",
            "test_capacity_qualification.py",
            "test_database_persistence.py",
            "test_database_entrypoints.py",
            "test_network_operations.py",
            "test_network_render.py",
            "test_network_entrypoints.py",
        ):
            path = Path("tests") / name
            (reviewed / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, reviewed / path)
        shutil.copyfile(ROOT / "uv.lock", reviewed / "uv.lock")
        for replay in (
            DELEGATED_REPLAY,
            TRANSITION_REPLAY + "exercise()",
            TRANSITION_REPLAY + INSTALLED_TRANSITION,
            CAPACITY_REPLAY,
            CONFIGURATION_REPLAY,
            DATABASE_REPLAY,
            NETWORK_REPLAY,
            ISOLATED_REPLAY,
            BOUNDED_REPLAY,
            COLD_REPLAY,
            STORAGE_REPLAY,
            AUDIT_REPLAY,
            ADMISSION_REPLAY,
            WORKFLOWS_REPLAY,
            METRICS_REPLAY,
            ARGO_CD_REPLAY,
            PILOT_REPLAY,
        ):
            self.command(
                environment / "bin/python",
                "-I",
                "-B",
                "-c",
                replay,
                reviewed,
                cwd=self.caller,
                environment=environment,
            )
        # Run the same fakes against the installed API with only the four archive
        # literals as input. Import it before selecting the checkout.
        self.command(
            environment / "bin/python",
            "-B",
            "-c",
            "from tests.test_perfeng_discovery import DiscoveryTests; import unittest; "
            "DiscoveryTests.entry = " + repr(INSTALLED_PERFENG) + "; unittest.main()",
            cwd=reviewed,
            environment=environment,
        )
        installed = installed_root / "k8s_infrastructure_provider/assets/_workers.py"
        original = installed.rename(installed.with_suffix(".original"))
        try:
            installed.write_text('raise AssertionError("ambient worker selected")\n')
            self.command(
                environment / "bin/python",
                "-B",
                "-m",
                "unittest",
                "tests.test_perfeng_discovery",
                "tests.test_argocd_diagnostics",
                "tests.test_argocd",
                "tests.test_argocd_status",
                "tests.test_asset_downloads.AssetDownloadTests.test_legacy_asset_commands_refuse_changed_bytes_from_an_unrelated_directory",
                "tests.test_database_entrypoints.DatabaseWorkerTests.test_original_worker_uses_stdin_and_emits_only_asset_json",
                "tests.test_database_entrypoints.DatabaseWorkerTests.test_reported_timeout_survives_supervision",
                "tests.test_database_entrypoints.DatabaseWorkerTests.test_noisy_report_remains_generic",
                "tests.test_network_entrypoints.NetworkWorkerTests.test_original_worker_reads_supplied_bytes_and_returns_private_files",
                cwd=reviewed,
                environment=environment,
            )
        finally:
            original.replace(installed)

    def check_reviewed_transport(self, environment: Path, installed_root: Path) -> None:
        from src.k8s_infrastructure_provider.sources import source_paths

        reviewed = self.root / "reviewed"
        for name in source_paths(ROOT):
            destination = reviewed / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, destination)
        for path in ("charts/resource-metrics", "addons/resource-metrics"):
            shutil.copytree(ROOT / path, reviewed / path)
        check_cli(environment, reviewed, self.caller)
        self.check_checkout_commands(environment, reviewed, installed_root)
        transport = reviewed / "src/k8s_infrastructure_provider/assets/_transport.py"
        with transport.open("a", encoding="utf-8") as source:
            source.write(
                "\ndef fetch_assets(assets, *, limit):\n    return [b'reviewed revision']\n"
            )
        self.command(
            environment / "bin/python",
            "-I",
            "-B",
            "-c",
            REVIEWED_PROBE,
            reviewed,
            installed_root,
            cwd=self.caller,
            environment=environment,
        )
        schema = reviewed / "src/k8s_infrastructure_provider/host_admission/request.schema.json"
        schema.unlink()
        self.command(
            environment / "bin/python",
            "-I",
            "-B",
            "-c",
            """
import contextlib, io, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts import host_admission_cli as cli
from tests.test_host_admission import request
Path("valid-request.json").write_text(json.dumps(request()))
with contextlib.redirect_stdout(io.StringIO()) as output:
    assert cli.main(["preview", "--request", "valid-request.json"]) == 1
assert json.loads(output.getvalue())["reason"] == "missing-prerequisite"
""",
            reviewed,
            cwd=self.caller,
            environment=environment,
        )
        shutil.copyfile(ROOT / schema.relative_to(reviewed), schema)
        for missing in (
            reviewed / "src/k8s_infrastructure_qualification/_jobs.py",
            reviewed / "src/k8s_infrastructure_qualification/registered_audit/_scope.py",
            reviewed / "src/k8s_infrastructure_qualification/registered_audit/_projection.py",
            reviewed / "src/k8s_infrastructure_qualification/registered_audit/_source.py",
            reviewed / "src/k8s_infrastructure_qualification/registered_audit/_evidence.py",
            reviewed / "src/k8s_infrastructure_qualification/registered_audit/_witness.py",
            reviewed / "src/k8s_infrastructure_qualification/registered_audit/_compat.py",
            reviewed / "src/k8s_infrastructure_provider/network/_assets.py",
            reviewed / "src/k8s_infrastructure_provider/network/_cli.py",
            reviewed / "src/k8s_infrastructure_provider/transition/_cli.py",
            reviewed / "src/k8s_infrastructure_provider/transition/_files.py",
            reviewed / "src/k8s_infrastructure_provider/transition/_journal.py",
            reviewed / "src/k8s_infrastructure_provider/transition/_operations.py",
            reviewed / "src/k8s_infrastructure_provider/transition/_review.py",
            reviewed / "src/k8s_infrastructure_qualification/transition/_drill.py",
            reviewed / "src/k8s_infrastructure_provider/capacity/_policy.py",
            reviewed / "src/k8s_infrastructure_provider/capacity/_repair.py",
            reviewed / "src/k8s_infrastructure_provider/capacity/_cli.py",
            reviewed / "src/k8s_infrastructure_qualification/capacity/_scheduler.py",
            reviewed / "src/k8s_infrastructure_provider/capacity/_foundation.py",
            reviewed / "src/k8s_infrastructure_provider/configuration/_validation.py",
            reviewed / "src/k8s_infrastructure_provider/network/_compat.py",
            reviewed / "src/k8s_infrastructure_provider/network/_operations.py",
            reviewed / "src/k8s_infrastructure_provider/network/_resources.py",
            reviewed / "src/k8s_infrastructure_qualification/network/_checks.py",
            reviewed / "src/k8s_infrastructure_qualification/network/_fixtures.py",
            reviewed / "src/k8s_infrastructure_qualification/network/_tls.py",
            reviewed / "src/k8s_infrastructure_provider/delegated_argo/_assets.py",
            reviewed / "src/k8s_infrastructure_provider/delegated_argo/_cli.py",
            reviewed / "src/k8s_infrastructure_provider/delegated_argo/_compat.py",
            reviewed / "src/k8s_infrastructure_provider/delegated_argo/_delegation.py",
            reviewed / "src/k8s_infrastructure_provider/delegated_argo/_operations.py",
            reviewed / "src/k8s_infrastructure_provider/delegated_argo/_policy.py",
            reviewed / "src/k8s_infrastructure_provider/delegated_argo/_render.py",
            reviewed / "src/k8s_infrastructure_provider/delegated_argo/_schema.py",
            reviewed / "src/k8s_infrastructure_provider/delegated_argo/_security.py",
            reviewed / "src/k8s_infrastructure_qualification/delegated_argo/_checks.py",
            reviewed / "src/k8s_infrastructure_provider/database/_assets.py",
            reviewed / "src/k8s_infrastructure_provider/database/_checkout.py",
            reviewed / "src/k8s_infrastructure_provider/database/_cli.py",
            reviewed / "src/k8s_infrastructure_provider/database/_compat.py",
            reviewed / "src/k8s_infrastructure_provider/database/_operations.py",
            reviewed / "src/k8s_infrastructure_provider/database/_pins.py",
            reviewed / "src/k8s_infrastructure_provider/database/_policy.py",
            reviewed / "src/k8s_infrastructure_qualification/database/_probes.py",
            reviewed / "src/k8s_infrastructure_qualification/database/_checkout.py",
            reviewed / "src/k8s_infrastructure_qualification/database/_qualification.py",
            reviewed / "src/k8s_infrastructure_qualification/database/_retention.py",
            reviewed / "src/k8s_infrastructure_provider/isolated/_cli.py",
            reviewed / "src/k8s_infrastructure_provider/isolated/_compat.py",
            reviewed / "src/k8s_infrastructure_provider/isolated/_lifecycle.py",
            reviewed / "src/k8s_infrastructure_provider/isolated/_profile.py",
            reviewed / "src/k8s_infrastructure_provider/isolated/_runtime.py",
            reviewed / "src/k8s_infrastructure_provider/isolated/_state.py",
            reviewed / "src/k8s_infrastructure_provider/isolated/_owner.py",
            reviewed / "src/k8s_infrastructure_provider/isolated/_removal.py",
            reviewed / "src/k8s_infrastructure_provider/resource_peaks/_cli.py",
            reviewed / "src/k8s_infrastructure_provider/resource_peaks/_compat.py",
            reviewed / "src/k8s_infrastructure_provider/resource_peaks/_inventory.py",
            reviewed / "src/k8s_infrastructure_provider/resource_peaks/_model.py",
            reviewed / "src/k8s_infrastructure_provider/resource_peaks/_native.py",
            reviewed / "src/k8s_infrastructure_provider/resource_peaks/_sampling.py",
            reviewed / "src/k8s_infrastructure_provider/resource_peaks/_summary.py",
            reviewed / "src/k8s_infrastructure_provider/image_staging/_attempt.py",
            reviewed / "src/k8s_infrastructure_provider/image_staging/_catalog.py",
            reviewed / "src/k8s_infrastructure_provider/image_staging/_native.py",
            reviewed / "src/k8s_infrastructure_provider/image_staging/_policy.py",
            reviewed / "src/k8s_infrastructure_provider/image_staging/_stage.py",
            reviewed / "src/k8s_infrastructure_provider/cold_start/_bootstrap.py",
            reviewed / "src/k8s_infrastructure_provider/cold_start/_checks.py",
            reviewed / "src/k8s_infrastructure_provider/cold_start/_cli.py",
            reviewed / "src/k8s_infrastructure_provider/cold_start/_compat.py",
            reviewed / "src/k8s_infrastructure_provider/cold_start/_docker.py",
            reviewed / "src/k8s_infrastructure_provider/cold_start/_foundation.py",
            reviewed / "src/k8s_infrastructure_provider/cold_start/_preparation.py",
            reviewed / "src/k8s_infrastructure_provider/cold_start/_types.py",
            reviewed / "src/k8s_infrastructure_provider/bounded_docker/_compat.py",
            reviewed / "src/k8s_infrastructure_provider/bounded_docker/_creation.py",
            reviewed / "src/k8s_infrastructure_provider/bounded_docker/_protocol.py",
            reviewed / "src/k8s_infrastructure_provider/host_admission/_policy.py",
            reviewed / "src/k8s_infrastructure_provider/host_admission/_request.py",
            reviewed / "src/k8s_infrastructure_provider/host_admission/_observation.py",
            reviewed / "src/k8s_infrastructure_provider/host_admission/_cli.py",
            reviewed / "src/k8s_infrastructure_provider/host_admission/_compat.py",
            reviewed / "src/k8s_infrastructure_provider/argo_workflows/_namespace.py",
            reviewed / "src/k8s_infrastructure_provider/argo_workflows/_operator.py",
            reviewed / "src/k8s_infrastructure_provider/argo_workflows/_plan.py",
            reviewed / "src/k8s_infrastructure_provider/assets/_workflows.py",
            reviewed / "src/k8s_infrastructure_provider/assets/_argo.py",
            reviewed / "src/k8s_infrastructure_provider/resource_metrics/_certificates.py",
            reviewed / "src/k8s_infrastructure_provider/resource_metrics/_chart.py",
            reviewed / "src/k8s_infrastructure_provider/resource_metrics/_compat.py",
            reviewed / "src/k8s_infrastructure_provider/resource_metrics/_operations.py",
            reviewed / "src/k8s_infrastructure_provider/resource_metrics/_serving.py",
            reviewed / "src/k8s_infrastructure_provider/argo_cd/_selection.py",
            reviewed / "src/k8s_infrastructure_provider/argo_cd/_bootstrap.py",
            reviewed / "src/k8s_infrastructure_provider/argo_cd/_controllers.py",
            reviewed / "src/k8s_infrastructure_provider/rollout/_summary.py",
            reviewed / "src/k8s_infrastructure_provider/perfeng/_lifecycle.py",
            reviewed / "src/k8s_infrastructure_provider/perfeng/_policy.py",
            reviewed / "src/k8s_infrastructure_provider/runtime/_runner.py",
            reviewed / "src/k8s_infrastructure_provider/pilot/_plan.py",
            reviewed / "src/k8s_infrastructure_provider/pilot/_state.py",
            reviewed / "src/k8s_infrastructure_provider/pilot/_identity.py",
            reviewed / "src/k8s_infrastructure_provider/pilot/_runtime.py",
            reviewed / "src/k8s_infrastructure_provider/pilot/_lifecycle.py",
            reviewed / "src/k8s_infrastructure_provider/_local_kind.py",
            reviewed / "src/k8s_infrastructure_provider/_objects.py",
            reviewed / "src/k8s_infrastructure_provider/_kubectl.py",
            reviewed / "src/k8s_infrastructure_provider/records/_codec.py",
            reviewed / "src/k8s_infrastructure_provider/_quantities.py",
            reviewed / "src/k8s_infrastructure_provider/runtime/_diagnostics.py",
            reviewed / "src/k8s_infrastructure_provider/runtime/_processes.py",
            reviewed / "src/k8s_infrastructure_provider/_readiness.py",
            transport,
            reviewed / "src/k8s_infrastructure_provider/assets/_workers.py",
        ):
            missing.unlink()
            self.command(
                environment / "bin/python",
                "-I",
                "-B",
                "-c",
                MISSING_REVIEWED_PROBE,
                reviewed,
                ".".join(missing.relative_to(reviewed).with_suffix("").parts),
                cwd=self.caller,
                environment=environment,
            )
            shutil.copyfile(ROOT / missing.relative_to(reviewed), missing)

    def test_editable_and_staged_runtime_use_the_locked_environment(self) -> None:
        environment = self.root / "editable"
        staged = self.root / "legacy"
        staged.mkdir()
        for name in (".python-version", "pyproject.toml", "uv.lock"):
            shutil.copyfile(self.source / name, staged / name)
        self.command(
            "uv",
            "--no-config",
            "sync",
            "--locked",
            "--no-install-project",
            cwd=self.source,
            environment=environment,
        )
        self.command(
            "uv",
            "--no-config",
            "sync",
            "--check",
            "--locked",
            "--no-install-project",
            cwd=staged,
            environment=environment,
        )
        self.command(
            "uv", "--no-config", "sync", "--locked", cwd=self.source, environment=environment
        )
        self.check_reviewed_transport(environment, self.source / "src")
        self.check_install_and_uninstall(environment, self.source)

    def test_wheel_keeps_only_installable_code_and_passes_strict_types(self) -> None:
        environment = self.root / "installed"
        dist = self.root / "dist"
        self.command(
            "uv",
            "--no-config",
            "build",
            "--out-dir",
            dist,
            cwd=self.source,
            environment=environment,
        )
        (wheel,) = dist.glob("*.whl")
        with ZipFile(wheel) as archive:
            members = set(archive.namelist())
            self.assertEqual(
                sorted(
                    name
                    for name in members
                    if name.endswith(".py") and not Path(name).name.startswith("_")
                ),
                [],
                "Move implementations into _modules and export public names from __init__.py",
            )
            self.assertEqual(
                {name for name in members if ".dist-info/" not in name},
                {
                    "k8s_infrastructure_provider/__init__.py",
                    "k8s_infrastructure_provider/__main__.py",
                    "k8s_infrastructure_provider/cli/__init__.py",
                    "k8s_infrastructure_provider/cli/_command.py",
                    "k8s_infrastructure_provider/cli/_rehearsal.py",
                    "k8s_infrastructure_provider/assets/__init__.py",
                    "k8s_infrastructure_provider/assets/_compat.py",
                    "k8s_infrastructure_provider/assets/_workers.py",
                    "k8s_infrastructure_provider/_objects.py",
                    "k8s_infrastructure_provider/transition/__init__.py",
                    "k8s_infrastructure_provider/transition/_cli.py",
                    "k8s_infrastructure_provider/transition/_files.py",
                    "k8s_infrastructure_provider/transition/_journal.py",
                    "k8s_infrastructure_provider/transition/_operations.py",
                    "k8s_infrastructure_provider/transition/_review.py",
                    "k8s_infrastructure_qualification/transition/__init__.py",
                    "k8s_infrastructure_qualification/transition/_drill.py",
                    "k8s_infrastructure_provider/capacity/__init__.py",
                    "k8s_infrastructure_provider/capacity/_policy.py",
                    "k8s_infrastructure_provider/capacity/_repair.py",
                    "k8s_infrastructure_provider/capacity/_cli.py",
                    "k8s_infrastructure_qualification/capacity/_scheduler.py",
                    "k8s_infrastructure_qualification/capacity/__init__.py",
                    "k8s_infrastructure_provider/capacity/_foundation.py",
                    "k8s_infrastructure_provider/configuration/__init__.py",
                    "k8s_infrastructure_provider/configuration/_validation.py",
                    "k8s_infrastructure_provider/network/__init__.py",
                    "k8s_infrastructure_provider/network/_assets.py",
                    "k8s_infrastructure_provider/network/_cli.py",
                    "k8s_infrastructure_provider/network/_compat.py",
                    "k8s_infrastructure_provider/network/_operations.py",
                    "k8s_infrastructure_provider/network/_resources.py",
                    "k8s_infrastructure_qualification/network/__init__.py",
                    "k8s_infrastructure_qualification/network/_checks.py",
                    "k8s_infrastructure_qualification/network/_fixtures.py",
                    "k8s_infrastructure_qualification/network/_tls.py",
                    "k8s_infrastructure_provider/delegated_argo/__init__.py",
                    "k8s_infrastructure_provider/delegated_argo/_assets.py",
                    "k8s_infrastructure_provider/delegated_argo/_cli.py",
                    "k8s_infrastructure_provider/delegated_argo/_compat.py",
                    "k8s_infrastructure_provider/delegated_argo/_delegation.py",
                    "k8s_infrastructure_provider/delegated_argo/_operations.py",
                    "k8s_infrastructure_provider/delegated_argo/_policy.py",
                    "k8s_infrastructure_provider/delegated_argo/_render.py",
                    "k8s_infrastructure_provider/delegated_argo/_schema.py",
                    "k8s_infrastructure_provider/delegated_argo/_security.py",
                    "k8s_infrastructure_qualification/delegated_argo/__init__.py",
                    "k8s_infrastructure_qualification/delegated_argo/_checks.py",
                    "k8s_infrastructure_provider/database/__init__.py",
                    "k8s_infrastructure_provider/database/_assets.py",
                    "k8s_infrastructure_provider/database/_checkout.py",
                    "k8s_infrastructure_provider/database/_cli.py",
                    "k8s_infrastructure_provider/database/_compat.py",
                    "k8s_infrastructure_provider/database/_operations.py",
                    "k8s_infrastructure_provider/database/_pins.py",
                    "k8s_infrastructure_provider/database/_policy.py",
                    "k8s_infrastructure_qualification/database/__init__.py",
                    "k8s_infrastructure_qualification/database/_probes.py",
                    "k8s_infrastructure_qualification/database/_checkout.py",
                    "k8s_infrastructure_qualification/database/_qualification.py",
                    "k8s_infrastructure_qualification/database/_retention.py",
                    "k8s_infrastructure_provider/isolated/__init__.py",
                    "k8s_infrastructure_provider/isolated/_cli.py",
                    "k8s_infrastructure_provider/isolated/_compat.py",
                    "k8s_infrastructure_provider/isolated/_lifecycle.py",
                    "k8s_infrastructure_provider/isolated/_profile.py",
                    "k8s_infrastructure_provider/isolated/_runtime.py",
                    "k8s_infrastructure_provider/isolated/_state.py",
                    "k8s_infrastructure_provider/isolated/_owner.py",
                    "k8s_infrastructure_provider/isolated/_removal.py",
                    "k8s_infrastructure_provider/bounded_docker/__init__.py",
                    "k8s_infrastructure_provider/resource_peaks/__init__.py",
                    "k8s_infrastructure_provider/resource_peaks/_cli.py",
                    "k8s_infrastructure_provider/resource_peaks/_compat.py",
                    "k8s_infrastructure_provider/resource_peaks/_inventory.py",
                    "k8s_infrastructure_provider/resource_peaks/_model.py",
                    "k8s_infrastructure_provider/resource_peaks/_native.py",
                    "k8s_infrastructure_provider/resource_peaks/_sampling.py",
                    "k8s_infrastructure_provider/resource_peaks/_summary.py",
                    "k8s_infrastructure_provider/image_staging/__init__.py",
                    "k8s_infrastructure_provider/image_staging/_attempt.py",
                    "k8s_infrastructure_provider/image_staging/_catalog.py",
                    "k8s_infrastructure_provider/image_staging/_native.py",
                    "k8s_infrastructure_provider/image_staging/_policy.py",
                    "k8s_infrastructure_provider/image_staging/_stage.py",
                    "k8s_infrastructure_provider/cold_start/__init__.py",
                    "k8s_infrastructure_provider/cold_start/_bootstrap.py",
                    "k8s_infrastructure_provider/cold_start/_checks.py",
                    "k8s_infrastructure_provider/cold_start/_cli.py",
                    "k8s_infrastructure_provider/cold_start/_compat.py",
                    "k8s_infrastructure_provider/cold_start/_docker.py",
                    "k8s_infrastructure_provider/cold_start/_foundation.py",
                    "k8s_infrastructure_provider/cold_start/_preparation.py",
                    "k8s_infrastructure_provider/cold_start/_types.py",
                    "k8s_infrastructure_provider/bounded_docker/_compat.py",
                    "k8s_infrastructure_provider/bounded_docker/_creation.py",
                    "k8s_infrastructure_provider/bounded_docker/_protocol.py",
                    "k8s_infrastructure_provider/host_admission/__init__.py",
                    "k8s_infrastructure_provider/host_admission/_policy.py",
                    "k8s_infrastructure_provider/host_admission/_request.py",
                    "k8s_infrastructure_provider/host_admission/_observation.py",
                    "k8s_infrastructure_provider/host_admission/_cli.py",
                    "k8s_infrastructure_provider/host_admission/_compat.py",
                    "k8s_infrastructure_provider/host_admission/request.schema.json",
                    "k8s_infrastructure_provider/argo_workflows/__init__.py",
                    "k8s_infrastructure_provider/argo_workflows/_namespace.py",
                    "k8s_infrastructure_provider/argo_workflows/_operator.py",
                    "k8s_infrastructure_provider/argo_workflows/_plan.py",
                    "k8s_infrastructure_provider/resource_metrics/__init__.py",
                    "k8s_infrastructure_provider/resource_metrics/_certificates.py",
                    "k8s_infrastructure_provider/resource_metrics/_chart.py",
                    "k8s_infrastructure_provider/resource_metrics/_compat.py",
                    "k8s_infrastructure_provider/resource_metrics/_operations.py",
                    "k8s_infrastructure_provider/resource_metrics/_serving.py",
                    "k8s_infrastructure_provider/argo_cd/__init__.py",
                    "k8s_infrastructure_provider/argo_cd/_selection.py",
                    "k8s_infrastructure_provider/argo_cd/_bootstrap.py",
                    "k8s_infrastructure_provider/argo_cd/_controllers.py",
                    "k8s_infrastructure_provider/rollout/__init__.py",
                    "k8s_infrastructure_provider/rollout/_summary.py",
                    "k8s_infrastructure_provider/rollout/_compat.py",
                    "k8s_infrastructure_provider/perfeng/__init__.py",
                    "k8s_infrastructure_provider/perfeng/_compat.py",
                    "k8s_infrastructure_provider/perfeng/_lifecycle.py",
                    "k8s_infrastructure_provider/perfeng/_policy.py",
                    "k8s_infrastructure_provider/runtime/_runner.py",
                    "k8s_infrastructure_provider/pilot/__init__.py",
                    "k8s_infrastructure_provider/pilot/_plan.py",
                    "k8s_infrastructure_provider/pilot/_state.py",
                    "k8s_infrastructure_provider/pilot/_identity.py",
                    "k8s_infrastructure_provider/pilot/_runtime.py",
                    "k8s_infrastructure_provider/pilot/_lifecycle.py",
                    "k8s_infrastructure_provider/pilot/_compat.py",
                    "k8s_infrastructure_provider/records/__init__.py",
                    "k8s_infrastructure_provider/records/_codec.py",
                    "k8s_infrastructure_provider/_local_kind.py",
                    "k8s_infrastructure_provider/_kubectl.py",
                    "k8s_infrastructure_provider/_quantities.py",
                    "k8s_infrastructure_provider/registered/__init__.py",
                    "k8s_infrastructure_provider/registered/__main__.py",
                    "k8s_infrastructure_provider/registered/_create.py",
                    "k8s_infrastructure_provider/registered/_bootstrap.py",
                    "k8s_infrastructure_provider/registered/_identity.py",
                    "k8s_infrastructure_provider/registered/_plan_policy.py",
                    "k8s_infrastructure_provider/registered/_plans.py",
                    "k8s_infrastructure_provider/registered/_tofu.py",
                    "k8s_infrastructure_provider/registered/_destroy.py",
                    "k8s_infrastructure_provider/registered/_encryption.py",
                    "k8s_infrastructure_provider/registered/_files.py",
                    "k8s_infrastructure_provider/registered/_policy.py",
                    "k8s_infrastructure_provider/registered/_registry.py",
                    "k8s_infrastructure_provider/registered/_review.py",
                    "k8s_infrastructure_provider/runtime/__init__.py",
                    "k8s_infrastructure_provider/runtime/_diagnostics.py",
                    "k8s_infrastructure_provider/runtime/_processes.py",
                    "k8s_infrastructure_provider/sources/__init__.py",
                    "k8s_infrastructure_provider/sources/_archive.py",
                    "k8s_infrastructure_provider/_readiness.py",
                    "k8s_infrastructure_provider/assets/_argo.py",
                    "k8s_infrastructure_provider/assets/_kustomize.py",
                    "k8s_infrastructure_provider/assets/argo/base/kustomization.yaml",
                    "k8s_infrastructure_provider/assets/argo/minimal.yaml",
                    "k8s_infrastructure_provider/assets/_database.py",
                    "k8s_infrastructure_provider/assets/database/base/kustomization.yaml",
                    "k8s_infrastructure_provider/assets/database/minimal.yaml",
                    "k8s_infrastructure_provider/assets/database/checkout.yaml",
                    "k8s_infrastructure_provider/assets/_manifests.py",
                    "k8s_infrastructure_provider/assets/_publisher.py",
                    "k8s_infrastructure_provider/assets/cnpg-1.30.1.sig",
                    "k8s_infrastructure_provider/assets/_transport.py",
                    "k8s_infrastructure_provider/assets/_workflows.py",
                    "k8s_infrastructure_provider/assets/kind-storage.yaml",
                    "k8s_infrastructure_provider/declarations/__init__.py",
                    "k8s_infrastructure_provider/declarations/_validation.py",
                    "k8s_infrastructure_provider/py.typed",
                    "k8s_infrastructure_qualification/__init__.py",
                    "k8s_infrastructure_qualification/registered_audit/__init__.py",
                    "k8s_infrastructure_qualification/registered_audit/_scope.py",
                    "k8s_infrastructure_qualification/registered_audit/_projection.py",
                    "k8s_infrastructure_qualification/registered_audit/_source.py",
                    "k8s_infrastructure_qualification/registered_audit/_evidence.py",
                    "k8s_infrastructure_qualification/registered_audit/_witness.py",
                    "k8s_infrastructure_qualification/registered_audit/_compat.py",
                    "k8s_infrastructure_qualification/_jobs.py",
                    "k8s_infrastructure_qualification/py.typed",
                },
            )
            unpacked = self.root / "unpacked"
            archive.extractall(unpacked)
        # Import Linter resolves external packages only at the top level.
        # Allow urllib.parse for request matching while excluding network clients.
        self.command(
            Path(sys.executable).with_name("ruff"),
            "check",
            "--isolated",
            "--select",
            "TID251",
            "--config",
            'lint.flake8-tidy-imports.banned-api."urllib.request".msg = "Inject audit I/O"',
            unpacked / "k8s_infrastructure_qualification/registered_audit",
            cwd=self.caller,
            environment=environment,
        )
        self.command(
            Path(sys.executable).with_name("lint-imports"),
            "--no-cache",
            "--no-logo",
            self.source / "pyproject.toml",
            cwd=unpacked,
            environment=environment,
        )
        self.command(
            sys.executable,
            "-I",
            "-B",
            "-m",
            "mypy",
            "--config-file",
            self.source / "pyproject.toml",
            "--no-incremental",
            unpacked / "k8s_infrastructure_provider",
            unpacked / "k8s_infrastructure_qualification",
            cwd=self.caller,
            environment=environment,
        )
        self.command(
            "uv",
            "--no-config",
            "sync",
            "--locked",
            "--no-dev",
            "--no-install-project",
            cwd=self.source,
            environment=environment,
        )
        self.command(
            "uv",
            "--no-config",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--python",
            environment / "bin/python",
            wheel,
            cwd=self.caller,
            environment=environment,
        )
        stage_asset_cases(self.caller)
        with asset_http.environment(self.caller):
            self.command(
                environment / "bin/python",
                "-I",
                "-B",
                "-c",
                WHEEL_TRANSFER_PROBE,
                *sorted(
                    ".".join(Path(name).parent.parts)
                    for name in members
                    if name.endswith("/__init__.py")
                    and not any(part.startswith("_") for part in Path(name).parent.parts)
                ),
                cwd=self.caller,
                environment=environment,
            )
        self.command(
            "uv",
            "--no-config",
            "sync",
            "--locked",
            "--no-dev",
            "--extra",
            "tls",
            "--extra",
            "registered-declarations",
            "--extra",
            "host-admission",
            "--no-install-project",
            "--inexact",
            cwd=self.source,
            environment=environment,
        )
        (installed_root,) = environment.glob("lib/python*/site-packages")
        self.check_reviewed_transport(environment, installed_root)
        self.check_install_and_uninstall(environment, environment)
