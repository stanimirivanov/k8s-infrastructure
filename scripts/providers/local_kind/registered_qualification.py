"""Qualify pinned substrate capabilities on one disposable registered target."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import sys
import uuid
from collections.abc import Callable
from contextlib import redirect_stdout
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from threading import Event
from typing import cast

import yaml

from ... import bootstrap_failure as failure
from ...capabilities.argo_workflows import cli as workflows
from ...capabilities.database import assets as database_assets
from ...capabilities.database import qualification as database_probe
from ...capabilities.database import runtime as database
from ...capabilities.delegated_argo import config as argo_config
from ...capabilities.delegated_argo import policy as argo_policy
from ...capabilities.delegated_argo import qualification as argo_probe
from ...capabilities.delegated_argo import render as argo_render
from ...capabilities.delegated_argo import runtime as argo_runtime
from ...capabilities.delegated_argo.policy import resource
from ...capabilities.network import assets as network_assets
from ...capabilities.network import fixtures as network_fixtures
from ...capabilities.network import qualification as network_probe
from ...capabilities.network import runtime as network
from . import registered_audit, registered_database, runtime
from .kubernetes import create_identified, kube
from .minimal_demo import network as private_evidence
from .profile import LABEL, Target

PROFILE = "kind-recovery-qualification"
BASELINE = "kind-baseline"
PROBES = Path(__file__).resolve().parents[3] / "clusters/local-kind/iac-pilot/rehearsal/probes.yaml"
PERFENG_CHECKOUT = "kind-perfeng-checkout"


@dataclass(frozen=True)
class QualificationTarget(Target):
    """Use a pinned capability profile over the launcher's registered connection."""

    registration: str = ""
    cluster: str = ""
    provider_revision: str = ""
    selected_kubeconfig: Path = Path()
    expected_uid: str = ""
    docker_host: str = ""
    approved_templates: tuple[str, ...] = ()
    registered_profile: str = PROFILE
    database_capability: bool = False
    verified_create_digest: str = ""

    def __post_init__(self) -> None:
        if self.registered_profile == BASELINE and not re.fullmatch(
            "[0-9a-f]{64}", self.verified_create_digest
        ):
            raise ValueError("Baseline probes require the verified create receipt digest")
        port = self.https_port
        if self.registered_profile == PERFENG_CHECKOUT and (
            not isinstance(port, int) or not 11000 <= port <= 29999
        ):
            raise ValueError("Use a checkout HTTPS TCP port from 11000 through 29999")
        if self.database_capability and (
            self.registered_profile != PERFENG_CHECKOUT
            or self.consumer != "perfeng-checkout"
            or self.registration == "perfeng/checkout-439"
            or self.name == "perfeng-checkout-439"
        ):
            raise ValueError("Database qualification requires a separate Perfeng checkout")
        super().__post_init__()

    @property
    def name(self) -> str:
        return self.cluster

    @property
    def directory(self) -> Path:
        return self.state_root

    def path(self, suffix: str) -> Path:
        if suffix == "kubeconfig":
            return self.selected_kubeconfig
        raise ValueError("Registered qualification uses its dedicated kubeconfig and evidence path")


def target_identity(target: QualificationTarget) -> dict:
    """Return one identity input without embedding access credentials."""
    return {
        "target": {
            "registration": target.registration,
            "clusterName": target.name,
            "kubeSystemUid": target.expected_uid,
        },
        "context": target.context,
        "profile": target.registered_profile,
        "providerRevision": target.provider_revision,
        "consumer": target.consumer,
    }


def verify_incarnation(target: QualificationTarget) -> None:
    if runtime.incarnation(target) != target.expected_uid:
        raise ValueError("Registered qualification target identity changed")


def observe_nodes(target: QualificationTarget) -> dict:
    kube(target, ["wait", "--for=condition=Ready", "nodes", "--all", "--timeout=180s"])
    inventory = json.loads(kube(target, ["get", "nodes", "-o", "json"]))["items"]
    expected = {target.name + "-" + role: role for role in ("control-plane", "worker")}
    checkout = target.registered_profile == PERFENG_CHECKOUT
    if checkout:
        expected[target.name + "-worker2"] = "worker"
    if {item["metadata"]["name"] for item in inventory} != set(expected):
        raise ValueError("Registered qualification node inventory differs")
    for item in inventory:
        labels = item["metadata"]["labels"]
        node_info = item["status"]["nodeInfo"]
        if (
            labels.get(LABEL) != target.consumer
            or labels.get("k8s-infrastructure.io/role") != expected[item["metadata"]["name"]]
            or node_info["architecture"] != "amd64"
            or node_info["operatingSystem"] != "linux"
            or node_info["kubeletVersion"] != "v1.35.0"
        ):
            raise ValueError("Registered qualification node role or selected runtime differs")
    return {
        item["metadata"]["name"]: {
            "role": expected[item["metadata"]["name"]],
            "capacity": item["status"]["capacity"],
            "allocatable": item["status"]["allocatable"],
        }
        for item in inventory
    }


def qualify_network(
    target: QualificationTarget, *, fixture_created: Callable[[dict], None] | None = None
) -> dict:
    """Install verified Cilium inputs and exercise the real loopback Gateway."""
    checkout = target.registered_profile == PERFENG_CHECKOUT
    network.require_fresh_cni(target)
    shared, documents = network_assets.render(
        target,
        *network_assets.download(),
        gateway_node_labels={"perfeng.io/node-type": "sut"} if checkout else None,
    )
    network.install_apis(target, shared, documents)
    network.apply_objects(target, [d for d in documents if d["kind"] != "Namespace"])
    installed = network.observe(
        target, shared, documents, source={"providerRevision": target.provider_revision}
    )
    nodes = observe_nodes(target)
    selected, foreign = network_fixtures.namespaces(target)
    workloads = network_fixtures.workloads(target)
    generator = "worker"
    sut = "worker2" if checkout else "worker"
    if checkout:
        for item in workloads:
            if item["kind"] == "Pod" and item["metadata"]["namespace"] == selected:
                node_type = "sut" if item["metadata"]["name"] == "echo" else "generator"
                item["spec"]["nodeSelector"]["perfeng.io/node-type"] = node_type
    namespaces = network_probe.create_fixtures(
        target, documents=workloads, namespace_created=fixture_created
    )
    placement = {
        (selected, "echo"): sut,
        (selected, "client"): generator,
        (foreign, "echo"): "control-plane",
        (foreign, "client"): "control-plane",
    }
    # Workload placement is checked independently of the rendered selectors.
    for (namespace, name), node_suffix in placement.items():
        node = kube(
            target, ["-n", namespace, "get", "pod", name, "-o", "jsonpath={.spec.nodeName}"]
        ).strip()
        if node != f"{target.name}-{node_suffix}":
            raise ValueError("Neutral network workload was placed outside the reviewed node")
    endpoint = f"http://echo.{selected}.svc.cluster.local:8080/status/200"
    network_probe.expect_probe(target, selected, endpoint, (0, 200))
    if checkout:
        network_probe.expect_probe(target, foreign, endpoint, (0, 200))
    address = ipaddress.IPv4Address(
        kube(
            target, ["-n", selected, "get", "service", "echo", "-o", "jsonpath={.spec.clusterIP}"]
        ).strip()
    )
    scoped_endpoint = f"http://{address}:8080/status/200"
    network_probe.expect_probe(target, foreign, scoped_endpoint, (0, 200))
    kube(target, ["create", "-f", "-"], network_fixtures.policies(target))
    network_probe.expect_probe(target, selected, endpoint, (0, 200))
    network_probe.expect_probe(target, foreign, scoped_endpoint, (28, 0))
    hostname = "qualification.invalid"
    gateways: list[dict] = []

    def remember_gateway(item: dict) -> None:
        if fixture_created is not None:
            fixture_created(item)
        gateways.append(item)

    listener_port = 8443
    private_address = None
    if checkout:
        listener_port = network.require_profile(target)
        private_address = ipaddress.IPv4Address(
            kube(
                target,
                [
                    "get",
                    "node",
                    f"{target.name}-{sut}",
                    "-o",
                    'jsonpath={.status.addresses[?(@.type=="InternalIP")].address}',
                ],
            ).strip()
        )
        tls = network_probe.tls(
            target,
            hostname,
            gateway_created=remember_gateway,
            listener_port=listener_port,
            private_address=private_address,
        )
    else:
        tls = network_probe.tls(target, hostname, gateway_created=remember_gateway)
    # Withdraw the neutral listener so the consumer can reconcile its Gateway.
    verify_incarnation(target)
    [gateway] = gateways
    database_probe.uid_delete(target, gateway)
    kube(
        target,
        ["-n", selected, "wait", "--for=delete", "gateway/neutral-https", "--timeout=120s"],
    )
    for namespace in (selected, foreign):
        database_probe.uid_delete(target, namespaces[namespace])
        kube(target, ["wait", "--for=delete", f"namespace/{namespace}", "--timeout=120s"])
    evidence = {
        "versions": {
            "cilium": installed["ciliumVersion"],
            "gatewayApi": installed["gatewayAPIVersion"],
        },
        "nodes": nodes,
        "clusterDNS": True,
        "crossNamespacePolicy": True,
        "https": tls,
        "qualificationGatewayRemoved": True,
    }
    if checkout:
        evidence["listener"] = {
            "gatewayClass": installed["gatewayClass"],
            "hostAddress": "127.0.0.1",
            "privateAddress": str(private_address),
            "port": listener_port,
        }
        evidence["fixturePlacement"] = {
            f"{ns}/{name}": f"{target.name}-{node}" for (ns, name), node in placement.items()
        }
    return evidence


def _check_fixture_namespace(target: QualificationTarget, namespace: dict) -> None:
    metadata = namespace["metadata"]
    observed = kube(
        target, ["get", "namespace", metadata["name"], "-o", "jsonpath={.metadata.uid}"]
    )
    if observed.strip() != metadata["uid"]:
        raise ValueError("The storage fixture namespace identity differs")


def _check_storage_job(target: QualificationTarget, job: dict) -> None:
    metadata = job["metadata"]
    actual = json.loads(
        kube(target, ["-n", metadata["namespace"], "get", "job", metadata["name"], "-o", "json"])
    )
    if actual["metadata"]["uid"] != metadata["uid"]:
        raise ValueError("A storage fixture Job identity differs")
    conditions = {
        condition["type"]
        for condition in actual["status"].get("conditions", [])
        if condition["status"] == "True"
    }
    if "Failed" in conditions or "Complete" not in conditions:
        raise ValueError("A storage fixture Job did not complete successfully")


def qualify_storage(
    target: QualificationTarget, *, fixture_created: Callable[[dict], None]
) -> dict:
    """Run the pinned Kubernetes DNS and standard persistent-volume Jobs."""
    namespace, *documents = yaml.safe_load_all(PROBES.read_text(encoding="utf-8"))
    [claim] = (item for item in documents if item["kind"] == "PersistentVolumeClaim")
    jobs = [item for item in documents if item["kind"] == "Job"]
    if len(jobs) != 2 or {job["metadata"]["name"] for job in jobs} != {"dns", "pvc"}:
        raise ValueError("The storage fixture requires the DNS and PVC Jobs")
    name = namespace["metadata"]["name"]
    if kube(target, ["get", "namespace", name, "--ignore-not-found", "-o", "name"]).strip():
        raise ValueError("The storage fixture namespace is already in use")
    verify_incarnation(target)
    created_namespace = create_identified(target, namespace)
    fixture_created(created_namespace)
    _check_fixture_namespace(target, created_namespace)

    created_claim = create_identified(target, claim)
    fixture_created(created_claim)
    created_jobs = []
    for job in jobs:
        created = create_identified(target, job)
        fixture_created(created)
        created_jobs.append(created)
    kube(
        target,
        [
            "-n",
            name,
            "wait",
            "--for=condition=Complete",
            "--timeout=150s",
            *(f"job/{job['metadata']['name']}" for job in created_jobs),
        ],
        request_timeout=160,
    )
    _check_fixture_namespace(target, created_namespace)
    for job in created_jobs:
        _check_storage_job(target, job)
    actual = json.loads(
        kube(target, ["-n", name, "get", "pvc", claim["metadata"]["name"], "-o", "json"])
    )
    if actual["metadata"]["uid"] != created_claim["metadata"]["uid"]:
        raise ValueError("The storage fixture claim identity differs")
    if actual["status"]["phase"] != "Bound" or actual["spec"]["storageClassName"] != "standard":
        raise ValueError("Neutral standard volume did not bind")
    verify_incarnation(target)
    if target.registered_profile == PERFENG_CHECKOUT:
        database_probe.uid_delete(target, created_namespace)
        kube(target, ["wait", "--for=delete", f"namespace/{name}", "--timeout=120s"])
    return {
        "storageClass": "standard",
        "claimPhase": "Bound",
        "persistentReadWrite": True,
        "serviceDNS": True,
    }


def qualify_database(target: QualificationTarget) -> dict:
    """Check PostgreSQL read/write and the native retained-volume rebind."""
    assets = database_assets.download()
    groups = database_assets.render(target, assets)
    documents = [item for group in groups.values() for item in group] + [
        database_assets.storage_class(target)
    ]
    capacity = database.verify_driver(
        target, assets["kind-storage"], docker_host=target.docker_host
    )
    installed = database.install_rendered(
        target, groups, documents, capacity, source={"providerRevision": target.provider_revision}
    )
    namespace = target.consumer + "-database-qual"
    kube(
        target,
        ["create", "-f", "-"],
        [resource("Namespace", namespace, None), database_probe.cluster(target, namespace)],
    )
    primary = database_probe.primary(target, namespace)
    marker = str(uuid.uuid4())
    database_probe.sql(
        target,
        namespace,
        primary,
        f"CREATE TABLE neutral_persistence(marker text PRIMARY KEY); "
        f"INSERT INTO neutral_persistence VALUES ('{marker}');",
    )
    if (
        database_probe.sql(target, namespace, primary, "SELECT marker FROM neutral_persistence;")
        != marker
    ):
        raise ValueError("Neutral PostgreSQL read returned a different marker")
    retained = database_probe.retention(target, namespace, marker)
    return {
        "versions": installed["versions"],
        "storageClass": installed["storageClass"],
        "postgresReadWrite": True,
        "retention": retained,
    }


def qualify_workflows(target: QualificationTarget) -> dict:
    """Install the existing managed Workflows authority and exercise owner approval."""
    delegation = argo_config.Delegation(
        target.consumer,
        (target.consumer + "-database-qual",),
        (argo_probe.FIXTURE, *target.approved_templates),
    )
    selected = argo_config.selection()["workflows"]
    manifest = argo_config.parse_asset(workflows.download_manifest(selected), selected)
    shared = [
        item for item in manifest if item["kind"] in {"CustomResourceDefinition", "PriorityClass"}
    ]
    for item in shared:
        item["metadata"].setdefault("labels", {}).update(
            argo_config.labels(delegation, shared=True)
        )
    schema = next(item for item in shared if item["metadata"]["name"] == "workflows.argoproj.io")
    namespaces = [
        resource("Namespace", name, None) for name in (delegation.controllers, delegation.managed)
    ]
    controllers = argo_render.controllers(
        manifest, delegation.controllers, delegation, workflows=True
    )
    roles = [
        item
        for item in argo_policy.delegated_roles(delegation)
        if item["metadata"].get("namespace") == delegation.managed
        and item["metadata"]["name"].startswith("release-")
    ]
    admission = argo_policy.admission(delegation, schema)
    documents = argo_policy.stamp([*namespaces, *controllers, *roles, *admission], delegation)
    argo_runtime.inventory(target, shared, documents, complete=False)
    argo_runtime.write(target, [*namespaces, *shared])
    for item in shared:
        if item["kind"] == "CustomResourceDefinition":
            kube(
                target,
                [
                    "wait",
                    "--for=condition=Established",
                    "crd/" + item["metadata"]["name"],
                    "--timeout=90s",
                ],
            )
    argo_runtime.write(target, admission)
    argo_runtime.verify_admission(target, admission)
    argo_runtime.write(target, [*controllers, *roles])
    for name in ("workflow-controller", "argo-server"):
        kube(
            target,
            [
                "-n",
                delegation.controllers,
                "rollout",
                "status",
                f"deployment/{name}",
                "--timeout=150s",
            ],
        )
    return {
        "version": selected["version"],
        "managedNamespace": delegation.managed,
        "approvedTemplate": argo_probe.FIXTURE,
        "approvedOwnerTemplates": list(target.approved_templates),
        **argo_probe.qualify_owner_workflow(target, delegation),
    }


def _recovery_operations(
    approved_policy: Path,
) -> tuple[tuple[str, Callable[[QualificationTarget], dict]], ...]:
    return (
        ("network", qualify_network),
        ("database", qualify_database),
        ("workflows", qualify_workflows),
        ("audit", partial(registered_audit.qualify, approved_policy=approved_policy)),
    )


def _read_receipt(path: Path, identity: dict, phases: tuple[str, ...]) -> dict:
    evidence = json.loads(registered_audit.read_private(path, 65536))
    if not isinstance(evidence, dict) or any(
        evidence.get(key) != value for key, value in identity.items()
    ):
        raise ValueError("Qualification receipt differs from the exact registered target")
    capabilities = evidence.get("capabilities")
    outcome = evidence.get("outcome")
    if (
        outcome not in ("running", "failed", "qualified")
        or not isinstance(capabilities, dict)
        or set(capabilities) != set(phases[: len(capabilities)])
        or not all(isinstance(value, dict) and value for value in capabilities.values())
        or (outcome == "qualified" and set(capabilities) != set(phases))
    ):
        raise ValueError("Qualification receipt has invalid completed phases")
    return evidence


def qualify(target: QualificationTarget, approved_policy: Path | None) -> dict:
    """Resume exact completed phases privately under the registered lock."""
    verify_incarnation(target)
    receipt = target.directory / "substrate-qualification.json"
    identity = target_identity(target)
    access = {
        "kubeconfigPath": str(target.path("kubeconfig")),
        "capabilityEvidencePath": str(receipt),
    }

    def record_fixture(phase: str, item: dict) -> None:
        metadata = item["metadata"]
        resource = {
            "apiVersion": item["apiVersion"],
            "kind": item["kind"],
            "name": metadata["name"],
        }
        if "namespace" in metadata:
            resource["namespace"] = metadata["namespace"]
        recorded = cast(dict[str, list[dict]], evidence.setdefault("fixtureIdentities", {}))
        existing = recorded.get(phase, [])
        recorded[phase] = [
            entry
            for entry in existing
            if any(entry.get(key) != value for key, value in resource.items())
        ] + [resource | {"uid": metadata["uid"]}]
        private_evidence.save_receipt(receipt, evidence)

    if target.database_capability:
        identity["databaseCapability"] = True

    if target.registered_profile == BASELINE:
        if approved_policy is not None:
            raise ValueError("Baseline storage qualification does not use a delegated audit policy")
        identity["verifiedCreateSha256"] = target.verified_create_digest
        operations = (
            (
                "storage",
                partial(qualify_storage, fixture_created=partial(record_fixture, "storage")),
            ),
        )
    elif target.registered_profile == PERFENG_CHECKOUT:
        if approved_policy is not None:
            policy = approved_policy.read_bytes()
            digest = hashlib.sha256(policy).hexdigest()
            if approved_policy.name != f"audit-policy.{digest}.json":
                raise ValueError("Checkout audit policy differs from its reviewed digest")
            identity["approvedAuditPolicySha256"] = digest
            access["approvedAuditPolicyPath"] = str(approved_policy)
        identity["httpsPort"] = target.https_port
        operations = (
            (
                "network",
                partial(qualify_network, fixture_created=partial(record_fixture, "network")),
            ),
            (
                "storage",
                partial(qualify_storage, fixture_created=partial(record_fixture, "storage")),
            ),
        )
    else:
        if approved_policy is None:
            raise ValueError("Recovery qualification requires the approved audit policy")
        _, digest = registered_audit.approved_scope(approved_policy)
        identity["approvedAuditPolicySha256"] = digest
        access["approvedAuditPolicyPath"] = str(approved_policy)

        operations = _recovery_operations(approved_policy)
    phases = tuple(name for name, _ in operations)
    if target.database_capability:
        phases += ("database",)
    try:
        evidence = _read_receipt(receipt, identity, phases)
    except FileNotFoundError:
        evidence = {
            **identity,
            "capabilities": {},
            "privateAccess": access,
        }
    if evidence.get("outcome") == "qualified" and not target.database_capability:
        return evidence
    evidence["outcome"] = "running"
    evidence.pop("failure", None)
    capabilities = cast(dict[str, dict], evidence["capabilities"])

    try:
        private_evidence.save_receipt(receipt, evidence)
        if target.database_capability:
            with failure.phase("database-assets", "dependency-failure"):
                selected = registered_database.prepare(target)
            with failure.phase("database-preflight", "ownership-refusal"):
                if "database" in capabilities:
                    recorded = evidence.get("fixtureIdentities", {}).get("database")
                    if not isinstance(recorded, list):
                        raise ValueError("Qualified checkout database ownership journal is missing")
                    current = registered_database.verify_installed(
                        target,
                        selected,
                        recorded,
                        capabilities["database"],
                        docker_host=target.docker_host,
                    )
                    capabilities["database"].update(current)
                else:
                    registered_database.require_vacant(target, selected)
                verify_incarnation(target)
            operations += (
                (
                    "database",
                    partial(
                        registered_database.qualify,
                        selected=selected,
                        record_created=partial(record_fixture, "database"),
                        docker_host=target.docker_host,
                    ),
                ),
            )
        for name, run in operations:
            if name in capabilities:
                continue
            with failure.phase(name, "dependency-failure"):
                verify_incarnation(target)
                result = run(target)
                verify_incarnation(target)
                capabilities[name] = result
                private_evidence.save_receipt(receipt, evidence)
        verify_incarnation(target)
        evidence["outcome"] = "qualified"
        private_evidence.save_receipt(receipt, evidence)
    except (Exception, KeyboardInterrupt) as error:
        safe = failure.evidence(error, "registered-substrate", "dependency-failure")
        evidence.update(outcome="failed", failure=safe)
        private_evidence.save_receipt(receipt, evidence)
        raise failure.Failure(safe) from None
    return evidence


def collect_audit(target: QualificationTarget, approved_policy: Path, destination: Path) -> dict:
    """Copy a qualified target's bounded native witness into private custody."""
    verify_incarnation(target)
    _, digest = registered_audit.approved_scope(approved_policy)
    identity = target_identity(target) | {"approvedAuditPolicySha256": digest}
    phases = tuple(name for name, _ in _recovery_operations(approved_policy))
    receipt = _read_receipt(target.directory / "substrate-qualification.json", identity, phases)
    if receipt["outcome"] != "qualified":
        raise ValueError("Audit collection requires the exact qualified target receipt")
    audit = receipt["capabilities"]["audit"]
    registered_audit.collect(target, approved_policy, audit, destination)
    verify_incarnation(target)
    evidence = {**identity, "capabilities": {"audit": audit}}
    private_evidence.save_receipt(destination / "audit-collection.json", evidence)
    return evidence


def main() -> int:
    """Run after the registered launcher verifies plan, identity and lock."""
    cancelled = Event()
    try:
        arguments = sys.argv[1:]
        registered_profile = PROFILE
        verified_create_digest = ""
        database_capability = False
        if arguments[:1] == [BASELINE]:
            registered_profile, verified_create_digest, *arguments = arguments
        elif arguments[:1] == [PERFENG_CHECKOUT]:
            registered_profile = PERFENG_CHECKOUT
            arguments = arguments[1:]
            database_capability = arguments[:1] == ["--database"]
            if database_capability:
                arguments = arguments[1:]
        (
            cluster,
            registration,
            revision,
            evidence,
            config,
            uid,
            host,
            port,
            consumer,
            policy,
            templates,
            *output,
        ) = arguments
        if len(output) > 1 or (output and registered_profile != PROFILE):
            raise ValueError("Select one private audit collection destination")
        target = QualificationTarget(
            consumer=consumer,
            docker_context="default",
            state_root=Path(evidence),
            profile="isolated-local"
            if registered_profile == BASELINE
            else "isolated-network-local",
            https_port=None if registered_profile == BASELINE else int(port),
            registration=registration,
            cluster=cluster,
            provider_revision=revision,
            selected_kubeconfig=Path(config),
            expected_uid=uid,
            docker_host=host,
            approved_templates=tuple(json.loads(templates)),
            registered_profile=registered_profile,
            database_capability=database_capability,
            verified_create_digest=verified_create_digest,
        )
        seconds = 75 if output else 270 if registered_profile == BASELINE else 900
        with (
            runtime.registered_operation(9, cancelled),
            runtime.deadline(seconds),
            redirect_stdout(sys.stderr),
        ):
            if output:
                collect_audit(target, Path(policy), Path(output[0]))
            else:
                result = qualify(target, Path(policy) if policy else None)
                print(json.dumps(result, indent=2))
        if not cancelled.is_set():
            return 0
    except failure.Failure as error:
        print(json.dumps({"failure": error.evidence}), file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError):
        print(
            "Registered substrate qualification refused. Inspect private evidence.", file=sys.stderr
        )
    return 143 if cancelled.is_set() else 1
