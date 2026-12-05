"""Preview, install or qualify minimal-demo delegation on one explicit owned target."""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from threading import Event

from ..... import bootstrap_failure as failure
from .....capabilities.database import assets as database_assets
from .....capabilities.database import runtime as database_runtime
from .....capabilities.delegated_argo.policy import resource
from .....capabilities.host_admission import observation as host_observation
from .....capabilities.host_admission import policy as host_admission
from .....capabilities.network.resources import pod_bounds
from .....kube.objects import reference
from .....kube.quantities import quantity
from ... import lifecycle as consumer_lifecycle
from ... import runtime
from ...capacity.policy import envelope
from ...kubernetes import kube
from ...profile import (
    LABEL,
    MINIMAL_PROFILE,
    DelegationTarget,
    RegisteredKindTarget,
    Target,
    identity,
    load_profile,
)
from ...state import read_bounded
from .. import bootstrap as minimal_bootstrap
from .. import network as minimal_network
from . import launch_gate, probe, withdrawal_audit
from .policy import (
    ATTEMPT_LABEL,
    JOB_LABELS,
    OWNER_LABEL,
    RECONCILER,
    Operation,
    load_operation,
    namespaces,
    operations_namespace,
    render,
)

SECURITY = {
    "pod-security.kubernetes.io/enforce": "baseline",
    "pod-security.kubernetes.io/enforce-version": "v1.35",
}


def render_namespaces(target: DelegationTarget) -> list[dict]:
    documents = [resource("Namespace", ns, None) for ns in namespaces(target)]
    for item in documents:
        item["metadata"]["labels"] = {LABEL: target.consumer, **SECURITY}
    return documents


def check_retained_storage_class(desired: dict, actual: dict) -> None:
    """Verify that the provider class still has the reviewed Retain settings."""
    for field in ("provisioner", "reclaimPolicy", "volumeBindingMode", "allowVolumeExpansion"):
        if desired[field] != actual.get(field):
            raise ValueError("Expected provider local-retained provisioning and Retain semantics")
    if any(actual.get(key) for key in ("parameters", "mountOptions", "allowedTopologies")) or any(
        actual["metadata"].get("annotations", {}).get(key) == "true"
        for key in (
            "storageclass.kubernetes.io/is-default-class",
            "storageclass.beta.kubernetes.io/is-default-class",
        )
    ):
        raise ValueError(
            "Retained storage exposure and placement options differ from provider contract"
        )


def check_prerequisites(target: DelegationTarget) -> None:
    desired = database_assets.storage_class(target)
    actual = database_runtime.inventory(target, [desired]).get(reference(desired))
    if actual is None:
        raise ValueError("Expected existing provider local-retained StorageClass")
    check_retained_storage_class(desired, actual)
    for item in render_namespaces(target):
        name = item["metadata"]["name"]
        found = json.loads(kube(target, ["get", "namespace", name, "-o", "json"]))
        if (
            found["metadata"].get("deletionTimestamp")
            or found["status"]["phase"] != "Active"
            or any(
                found["metadata"].get("labels", {}).get(key) != value
                for key, value in item["metadata"]["labels"].items()
            )
        ):
            raise ValueError(
                "Expected existing consumer-owned baseline app, data and support namespaces"
            )


def canonical_template(template: dict) -> dict:
    """Account only for Kubernetes 1.35 defaults on the finite reviewed PodSpec."""
    pod = deepcopy(template["spec"])
    pod.setdefault("dnsPolicy", "ClusterFirst")
    pod.setdefault("schedulerName", "default-scheduler")
    alias = pod.pop("serviceAccount", None)
    if alias is not None and alias != pod["serviceAccountName"]:
        raise ValueError("Unexpected deprecated ServiceAccount alias in approved template")
    if pod.get("initContainers") == []:
        pod.pop("initContainers")
    if pod.get("volumes") == []:
        pod.pop("volumes")
    for volume in pod.get("volumes", []):
        for source in ("configMap", "secret"):
            if source in volume:
                volume[source].setdefault("defaultMode", 420)
    for item in [*pod["containers"], *pod.get("initContainers", [])]:
        item.setdefault("terminationMessagePath", "/dev/termination-log")
        item.setdefault("terminationMessagePolicy", "File")
        for key in ("args", "command", "env", "envFrom", "volumeMounts"):
            if item.get(key) == []:
                item.pop(key)
        for env in item.get("env", []):
            reference_value = env.get("valueFrom", {}).get("fieldRef")
            if reference_value is not None:
                reference_value.setdefault("apiVersion", "v1")
        for values in item["resources"].values():
            for key, value in values.items():
                values[key] = quantity(value, cpu=key == "cpu")
    metadata = deepcopy(template.get("metadata", {}))
    if metadata.get("creationTimestamp") is None:
        metadata.pop("creationTimestamp", None)
    return {"spec": pod, "metadata": metadata}


def canonical_policy(kind: str, spec: dict) -> dict:
    value = deepcopy(spec)
    match_key = {
        "ValidatingAdmissionPolicy": "matchConstraints",
        "ValidatingAdmissionPolicyBinding": "matchResources",
    }.get(kind)
    if match_key and match_key in value:
        match = value[match_key]
        if match.get("matchPolicy") == "Equivalent":
            match.pop("matchPolicy")
        for field in (
            "namespaceSelector",
            "objectSelector",
            "excludeResourceRules",
            "resourceRules",
        ):
            if match.get(field) in ({}, []):
                match.pop(field)
        if not match:
            value.pop(match_key)
    return value


def check_document(desired: dict, actual: dict, *, type_checked: bool = True) -> None:
    kind = desired["kind"]
    for key in ("rules", "subjects", "roleRef", "automountServiceAccountToken"):
        if key in desired and actual.get(key) != desired[key]:
            raise ValueError("Demo authority differs from reviewed identity and permissions")
    if kind == "ServiceAccount" and (actual.get("secrets") or actual.get("imagePullSecrets")):
        raise ValueError("Demo ServiceAccount has unreviewed credentials")
    if kind == "PodTemplate" and canonical_template(desired["template"]) != canonical_template(
        actual["template"]
    ):
        raise ValueError("Approved demo PodTemplate drifted")
    if kind in {
        "ValidatingAdmissionPolicy",
        "ValidatingAdmissionPolicyBinding",
        "ResourceQuota",
    } and (canonical_policy(kind, desired["spec"]) != canonical_policy(kind, actual["spec"])):
        raise ValueError("Demo admission or quota scope drifted")
    if kind == "ResourceQuota" and type_checked:
        status = actual.get("status", {})
        hard = desired["spec"]["hard"]
        if status.get("hard") != hard or not hard.keys() <= status.get("used", {}).keys():
            raise ValueError("Demo quota accounting pending")
    if kind == "ValidatingAdmissionPolicy" and type_checked:
        status = actual.get("status", {})
        if (
            status.get("observedGeneration") != actual["metadata"]["generation"]
            or "typeChecking" not in status
        ):
            raise ValueError("Demo admission type checking pending")
        if status["typeChecking"].get("expressionWarnings"):
            raise ValueError("Demo admission has a Kubernetes CEL type warning")


def inspect(target: DelegationTarget, documents: list[dict], *, type_checked: bool = True) -> dict:
    known = database_runtime.inventory(target, documents)
    for item in documents:
        found = known.get(reference(item))
        if found is None:
            raise ValueError("Expected demo capability object is missing")
        check_document(item, found, type_checked=type_checked)
    return known


def install_group(target: DelegationTarget, documents: list[dict]) -> None:
    found = database_runtime.inventory(target, documents)
    for item in documents:
        actual = found.get(reference(item))
        if actual:
            check_document(item, actual, type_checked=False)
        else:
            kube(target, ["create", "--field-manager=k8s-infrastructure-demo", "-f", "-"], [item])


def inspect_existing_job(operation: Operation, actual: dict) -> None:
    wanted = operation.job()
    meta, expected_meta = actual["metadata"], wanted["metadata"]
    uid = meta.get("uid")
    if (
        not isinstance(uid, str)
        or not uid
        or meta.get("deletionTimestamp")
        or any(
            meta.get(key)
            for key in ("annotations", "ownerReferences", "finalizers", "generateName")
        )
        or any(meta.get(key) != expected_meta[key] for key in ("name", "namespace", "labels"))
    ):
        raise ValueError("Existing Job does not have the reviewed attempt identity")
    actual_spec, expected_spec = deepcopy(actual["spec"]), wanted["spec"]
    expected_spec.update(
        suspend=False,
        manualSelector=False,
        completionMode="NonIndexed",
        selector={"matchLabels": {JOB_LABELS[0]: uid}},
    )
    actual_template = actual_spec.pop("template")
    expected_template = expected_spec.pop("template")
    expected_template["metadata"]["labels"].update(
        dict(zip(JOB_LABELS, (uid, operation.name, uid, operation.name), strict=True))
    )
    if actual_spec != expected_spec or canonical_template(actual_template) != canonical_template(
        expected_template
    ):
        raise ValueError("Existing Job differs from the exact reviewed attempt")


def preflight_attempt(target: DelegationTarget, operation: Operation) -> bool:
    attempt_name = re.compile(r"demo-launch-[0-9a-f]{24}").fullmatch
    binding_names = {operation.launcher}
    if operation.observer:
        binding_names.add(operation.observer_binding)
    for ns in namespaces(target):
        grants = json.loads(
            kube(
                target,
                [
                    "-n",
                    ns,
                    "get",
                    "rolebindings",
                    "-o",
                    "json",
                ],
            )
        )["items"]
        for grant in grants:
            meta = grant["metadata"]
            labels = meta.get("labels", {})
            owner = labels.get(OWNER_LABEL)
            owned = labels.get(LABEL) == target.consumer and owner not in {None, "base"}
            delegated = any(
                subject["kind"] == "ServiceAccount"
                and subject.get("namespace") == operations_namespace(target)
                and attempt_name(subject["name"])
                for subject in grant.get("subjects", [])
            )
            if not (owned or delegated or attempt_name(meta["name"].removesuffix("-observer"))):
                continue
            if (
                owner != operation.launcher
                or meta["name"] not in binding_names
                or ns != operation.namespace
                or meta.get("deletionTimestamp")
            ):
                raise ValueError(
                    "Another reviewed attempt grant is still present; withdraw it before configuring a new attempt"
                )
        jobs = json.loads(
            kube(target, ["-n", ns, "get", "jobs", "-l", ATTEMPT_LABEL, "-o", "json"])
        )["items"]
        for job in jobs:
            meta = job["metadata"]
            marker = meta["labels"][ATTEMPT_LABEL]
            if not attempt_name(marker):
                continue
            if (ns, meta["name"], marker) == (
                operation.namespace,
                operation.name,
                operation.launcher,
            ):
                continue
            status = job.get("status", {})
            if (
                marker == operation.launcher
                or meta.get("deletionTimestamp")
                or status.get("active", 0) > 0
                or status.get("terminating", 0) > 0
                or not any(
                    condition["type"] in {"Complete", "Failed"} and condition["status"] == "True"
                    for condition in status.get("conditions", [])
                )
            ):
                raise ValueError("Another owned Job is active or its outcome is incomplete")
    return attempt_job(target, operation) is not None


def attempt_job(target: DelegationTarget, operation: Operation) -> dict | None:
    raw = kube(
        target,
        [
            "-n",
            operation.namespace,
            "get",
            "job",
            operation.name,
            "--ignore-not-found",
            "-o",
            "json",
        ],
    )
    if not raw.strip():
        return None
    job = json.loads(raw)
    inspect_existing_job(operation, job)
    return job


def wait_for_controls(target: DelegationTarget, controls: list[dict]) -> None:
    while True:
        try:
            inspect(target, controls)
            return
        except ValueError as error:
            if str(error) not in {
                "Demo admission type checking pending",
                "Demo quota accounting pending",
            }:
                raise
            runtime.remaining_timeout()
            time.sleep(1)


def launcher_marker(target: DelegationTarget, operation: Operation) -> str:
    return f"{target.consumer}-{operation.launcher}-job-marker"


def launcher_probe_actor(target: DelegationTarget, operation: Operation) -> list[str]:
    return [
        *probe.as_account(operations_namespace(target), operation.launcher),
        "--as-group=system:masters",
    ]


def prove_job_admission(
    target: DelegationTarget, operation: Operation, *, cutoff: str | None = None
) -> None:
    actor = launcher_probe_actor(target, operation)
    job_policy = f"{target.consumer}-{operation.launcher}-job"
    pending = {("admission-parameter-pending", job_policy)}
    if cutoff is not None:
        pending.add(("admission", launcher_marker(target, operation)))
    # An admission informer can lag a successful read of the PodTemplate
    # or the transition of the launcher policy from closed to time-bounded.
    while True:
        if cutoff is not None:
            launch_gate.require_in_window(cutoff)
        try:
            admitted = probe.create(target, operation.job(), actor)
            break
        except runtime.CommandFailure as error:
            if error.denial not in pending:
                raise
            runtime.remaining_timeout()
            time.sleep(1)
    if cutoff is not None and launch_gate.timestamp(
        admitted["metadata"].get("creationTimestamp")
    ) >= launch_gate.timestamp(cutoff):
        raise ValueError("Admission did not enforce the fixed launch cutoff")
    altered = operation.job()
    altered["spec"]["template"]["spec"]["serviceAccountName"] = "default"
    probe.denied(target, altered, actor, ("admission", job_policy))
    probe.assert_job_marker_required(target, operation, actor)


def configure(
    target: DelegationTarget,
    operation: Operation | None,
    *,
    checkpoint: Callable[[str], None] | None = None,
    stage_launch_gate: bool = False,
) -> None:
    if bool(operation and operation.launch_window_seconds) != stage_launch_gate:
        raise ValueError("Gated configure requires the registered attempt journal")
    if operation:
        try:
            withdrawal_path(target, operation).lstat()
        except FileNotFoundError:
            pass
        else:
            raise ValueError("Attempt has recorded withdrawal; configure a fresh reviewed attempt")
    check_prerequisites(target)
    existing_job = preflight_attempt(target, operation) if operation else False
    objects = render(target, operation)
    if operation and operation.observer and operation.observer["kind"] == "ServiceAccount":
        account = operation.observer
        raw = kube(
            target,
            ["-n", account["namespace"], "get", "serviceaccount", account["name"], "-o", "json"],
        )
        if json.loads(raw)["metadata"].get("deletionTimestamp"):
            raise ValueError("Reviewed deployment observer ServiceAccount is terminating")
    preflight = database_runtime.inventory(target, objects)
    if (
        existing_job
        and operation
        and operation.observer
        and ("RoleBinding", operation.observer_binding, operation.namespace) not in preflight
    ):
        raise ValueError("Used attempt is missing its reviewed observer binding")
    base = render(target) if operation else objects
    bindings = [item for item in objects if item["kind"] == "RoleBinding"]
    attempt_grants = [
        item for item in bindings if item["metadata"]["labels"][OWNER_LABEL] != "base"
    ]
    if stage_launch_gate and (
        existing_job or any(reference(grant) in preflight for grant in attempt_grants)
    ):
        raise ValueError("Gated preparation requires an unused Job and ungranted attempt")
    # A partially removed policy must not be silently repaired with its grants
    # still active. Withdraw the affected binding before resuming.
    if any(reference(item) in preflight for item in base if item["kind"] == "RoleBinding") and any(
        reference(item) not in preflight for item in base if item["kind"] != "RoleBinding"
    ):
        raise ValueError("Existing base grant has incomplete controls; withdraw it before recovery")
    if any(reference(item) in preflight for item in attempt_grants) and any(
        reference(item) not in preflight for item in objects if item["kind"] != "RoleBinding"
    ):
        raise ValueError(
            "Existing attempt grant has incomplete controls; withdraw it before recovery"
        )
    for item in objects:
        current = preflight.get(reference(item))
        if current:
            check_document(item, current, type_checked=False)
    namespaces_to_install = [item for item in objects if item["kind"] == "Namespace"]
    policies = [item for item in objects if item not in [*namespaces_to_install, *bindings]]
    if checkpoint:
        checkpoint("preflight")
    install_group(target, namespaces_to_install)
    if checkpoint:
        checkpoint("operations-namespace")
    install_group(target, policies)
    if checkpoint:
        checkpoint("controls-installed")
    with runtime.deadline(60):
        wait_for_controls(target, policies)
        # Only dry runs use the provider's authorization to reach the same
        # admission rules before the scoped RoleBindings become effective.
        privilege = "--as-group=system:masters"
        reconciler = [*probe.as_account(operations_namespace(target), RECONCILER), privilege]
        probe.prove_routine_admission(target, reconciler)
        if operation and not existing_job:
            if stage_launch_gate:
                probe.denied(
                    target,
                    operation.job(),
                    launcher_probe_actor(target, operation),
                    ("admission", launcher_marker(target, operation)),
                )
            else:
                prove_job_admission(target, operation)
        supports = namespaces(target)[2]
        service = resource(
            "Service",
            "delegation-admission-control",
            supports,
            spec={
                "type": "NodePort",
                "ports": [{"port": 443}],
            },
        )
        probe.denied(target, service, [], ("admission", f"{target.consumer}-demo-service"))
        volume = probe.claim(supports, "delegation-admission-control", "5Gi")
        probe.denied(target, volume, [], ("admission", f"{target.consumer}-database-storage-pvc"))
        if checkpoint:
            checkpoint("controls-verified")
        for grant in bindings:
            if stage_launch_gate and grant in attempt_grants:
                continue
            grant_key = reference(grant)
            if existing_job and grant in attempt_grants and grant_key not in preflight:
                continue
            install_group(target, [grant])
            if checkpoint:
                kind, name, namespace = reference(grant)
                checkpoint(f"{kind}/{namespace}/{name}")


def verify_gate_target(
    target: RegisteredKindTarget, operation: Operation, incarnation: str
) -> None:
    if operation.target != target.reviewed_identity() or target.kube_system_uid != incarnation:
        raise ValueError("Launch gate target differs from the reviewed attempt")
    current = json.loads(kube(target, ["get", "namespace", "kube-system", "-o", "json"]))
    if current["metadata"].get("uid") != incarnation:
        raise ValueError("Registered kind UID changed during launch preparation")


def gate_objects(
    target: RegisteredKindTarget, operation: Operation
) -> tuple[dict, dict, list[dict]]:
    owned = [
        item
        for item in render(target, operation)
        if item["metadata"]["labels"][OWNER_LABEL] == operation.launcher
    ]
    grants = {item["metadata"]["name"]: item for item in owned if item["kind"] == "RoleBinding"}
    return (
        grants[operation.observer_binding],
        grants[operation.launcher],
        [item for item in owned if item["kind"] != "RoleBinding"],
    )


def gate_policy(target: RegisteredKindTarget, operation: Operation, cutoff: str) -> dict:
    launch_gate.timestamp(cutoff)
    return next(
        item
        for item in render(target, operation, launch_cutoff=cutoff)
        if item["kind"] == "ValidatingAdmissionPolicy"
        and item["metadata"]["name"] == launcher_marker(target, operation)
    )


def verify_original_observer(target: RegisteredKindTarget, observer: dict, gate: dict) -> None:
    live = inspect(target, [observer])[reference(observer)]
    if launch_gate.resource_stamp(live) != gate["observerBinding"] or (
        launch_gate.cutoff(gate["observerBinding"], gate["durationSeconds"]) != gate["cutoff"]
    ):
        raise ValueError("Launch gate requires the original observer RoleBinding and cutoff")


def ensure_ungranted(target: RegisteredKindTarget, operation: Operation, binding: dict) -> None:
    if database_runtime.inventory(target, [binding]) or attempt_job(target, operation) is not None:
        raise ValueError("Launch gate requires an unused Job name and absent launcher RoleBinding")
    launcher = probe.as_account(operations_namespace(target), operation.launcher)
    probe.decision(target, launcher, "create", "jobs.batch", operation.namespace, yes=False)


def wait_for_launcher_create(
    target: RegisteredKindTarget, operation: Operation, peer: socket.socket, cutoff: str
) -> None:
    launcher = probe.as_account(operations_namespace(target), operation.launcher)
    with runtime.deadline(15):
        while True:
            launch_gate.require_in_window(cutoff)
            launch_gate.require_live(peer)
            if probe.allowed(target, launcher, "create", "jobs.batch", operation.namespace):
                return
            time.sleep(0.25)


def intended_binding(binding: dict, readiness: dict) -> dict:
    binding = deepcopy(binding)
    binding["metadata"]["annotations"] = {
        launch_gate.ACTIVATION_ANNOTATION: host_admission.digest(readiness)
    }
    return binding


def verify_launcher_binding(live: dict, intended: dict, gate: dict) -> dict:
    if live["metadata"].get("annotations") != intended["metadata"]["annotations"]:
        raise ValueError("Launcher RoleBinding does not match the recorded activation intent")
    stamp = launch_gate.resource_stamp(live)
    if launch_gate.timestamp(stamp["creationTimestamp"]) < launch_gate.timestamp(
        gate["activationIntent"]["verifiedAt"]
    ):
        raise ValueError("Launcher RoleBinding predates the recorded activation intent")
    if "activation" in gate and any(
        gate["activation"].get(key) != value for key, value in stamp.items()
    ):
        raise ValueError("The original launcher RoleBinding was replaced")
    return stamp


def verify_activation(
    target: RegisteredKindTarget,
    operation: Operation,
    incarnation: str,
    observer: dict,
    binding: dict,
    gate: dict,
) -> dict:
    verify_gate_target(target, operation, incarnation)
    verify_original_observer(target, observer, gate)
    cutoff = gate["cutoff"]
    inspect(
        target,
        [
            item
            for item in render(target, operation, launch_cutoff=cutoff)
            if item["kind"] != "RoleBinding"
            and item["metadata"]["labels"][OWNER_LABEL] == operation.launcher
        ],
    )
    live = inspect(target, [binding])[reference(binding)]
    return verify_launcher_binding(live, binding, gate)


def gate_identity(target: RegisteredKindTarget, operation: Operation, incarnation: str) -> dict:
    return {
        **identity(target),
        "incarnation": incarnation,
        "operationDigest": operation.digest,
        "providerRevision": target.provider_revision,
        **observer_handoff(operation),
    }


def verify_gate_intent(operation: Operation, incarnation: str, launcher: dict, gate: dict) -> dict:
    readiness = launch_gate.verify_readiness(gate.get("readiness"), operation, incarnation)
    binding = intended_binding(launcher, readiness)
    intent = gate["activationIntent"]
    if (
        intent["binding"] != binding
        or intent["cutoff"] != gate["cutoff"]
        or not launch_gate.timestamp(gate["observerBinding"]["creationTimestamp"])
        <= launch_gate.timestamp(gate["readinessVerifiedAt"])
        <= launch_gate.timestamp(intent["verifiedAt"])
        < launch_gate.timestamp(gate["cutoff"])
    ):
        raise ValueError("Launch gate activation intent is incomplete or mismatched")
    return binding


def reconcile_gate(
    target: RegisteredKindTarget,
    operation: Operation,
    incarnation: str,
    receipt: dict,
    path: Path,
    observer: dict,
    launcher: dict,
) -> dict:
    gate = receipt["launchGate"]
    binding = verify_gate_intent(operation, incarnation, launcher, gate)
    live = verify_activation(target, operation, incarnation, observer, binding, gate)
    current_job = attempt_job(target, operation)
    if current_job is not None:
        job = launch_gate.resource_stamp(current_job)
        if not (
            launch_gate.timestamp(live["creationTimestamp"])
            <= launch_gate.timestamp(job["creationTimestamp"])
            < launch_gate.timestamp(gate["cutoff"])
        ):
            raise ValueError("Observed Job was stamped outside the reviewed launch window")
        if gate.get("jobUID", job["uid"]) != job["uid"]:
            raise ValueError("Observed Job UID changed after activation")
        gate["jobUID"] = job["uid"]
    elif "jobUID" in gate:
        raise ValueError("Previously observed Job UID is no longer available")
    if "activation" not in gate:
        gate["activation"] = {**live, "verifiedAt": launch_gate.utc_now()}
    receipt.pop("failure", None)
    receipt.update(lastCompletedPhase="activation-reconciled", outcome="reconciled")
    launch_gate.record(path, receipt)
    return launch_gate.handoff(receipt, ready=False)


def configure_launch_gate(
    target: RegisteredKindTarget,
    operation: Operation,
    incarnation: str,
    readiness_fd: int | None,
    after_binding_create: Callable[[], None] | None,
) -> dict:
    duration = operation.launch_window_seconds
    if duration is None:
        raise ValueError("Launch gate requires a reviewed duration")
    path = launch_gate.receipt_path(target, operation)
    own = gate_identity(target, operation, incarnation)
    receipt = launch_gate.read(path, own, duration)
    observer, launcher, controls = gate_objects(target, operation)
    if receipt is not None and "activationIntent" in receipt["launchGate"]:
        return reconcile_gate(target, operation, incarnation, receipt, path, observer, launcher)
    fresh = receipt is None
    if receipt is None:
        receipt = launch_gate.new_receipt(own, duration)
    gate: dict = receipt["launchGate"]
    if not fresh and ("observerBinding" not in gate or "readiness" in gate):
        raise ValueError("Launch gate preparation is incomplete; inspect the original receipt")
    if not fresh:
        launch_gate.require_in_window(gate["cutoff"])
    with launch_gate.connection(readiness_fd) as peer:
        if fresh:
            launch_gate.reserve(path, {**receipt, "lastCompletedPhase": "reserved"})

        def checkpoint(phase: str) -> None:
            receipt["lastCompletedPhase"] = phase
            launch_gate.record(path, receipt)

        try:
            verify_gate_target(target, operation, incarnation)
            ensure_ungranted(target, operation, launcher)
            if fresh:
                checkpoint("target-verified")
                configure(target, operation, checkpoint=checkpoint, stage_launch_gate=True)
                if target.delegation_audit_policy is not None:
                    gate["auditStart"] = withdrawal_audit.start(target, operation)
                    checkpoint("audit-start-recorded")
                created = probe.create(target, observer, [], dry_run=False)
                gate["observerBinding"] = launch_gate.resource_stamp(created)
                gate["cutoff"] = launch_gate.cutoff(gate["observerBinding"], duration)
                checkpoint("observer-binding-recorded")
            verify_original_observer(target, observer, gate)
            cutoff = gate["cutoff"]
            launch_gate.require_in_window(cutoff)
            current = inspect(target, controls)
            ensure_ungranted(target, operation, launcher)
            readiness = launch_gate.await_readiness(peer, operation, incarnation, cutoff)
            gate.update(readiness=readiness, readinessVerifiedAt=launch_gate.utc_now())

            desired = gate_policy(target, operation, cutoff)
            old_metadata = current[reference(desired)]["metadata"]
            desired["metadata"].update(
                uid=old_metadata["uid"], resourceVersion=old_metadata["resourceVersion"]
            )
            if target.delegation_audit_policy is not None:
                # The cutoff policy can admit a permitted impersonator even
                # before the scoped launcher RoleBinding exists.
                gate["admissionMayOpen"] = {"markerPolicyUID": old_metadata["uid"]}
                checkpoint("admission-opening")
            else:
                checkpoint("watch-ready")
            kube(target, ["replace", "-f", "-"], [desired])
            with runtime.deadline(60):
                marker_binding = next(
                    item
                    for item in controls
                    if item["kind"] == "ValidatingAdmissionPolicyBinding"
                    and item["metadata"]["name"] == launcher_marker(target, operation)
                )
                wait_for_controls(target, [desired, marker_binding])
                prove_job_admission(target, operation, cutoff=cutoff)
            verify_gate_target(target, operation, incarnation)
            verify_original_observer(target, observer, gate)
            ensure_ungranted(target, operation, launcher)
            inspect(target, [desired, marker_binding])
            launch_gate.require_in_window(cutoff)
            launch_gate.require_live(peer)
            binding = intended_binding(launcher, readiness)
            gate["activationIntent"] = {
                "binding": binding,
                "cutoff": cutoff,
                "verifiedAt": launch_gate.utc_now(),
            }
            checkpoint("activation-intent")
            launch_gate.require_in_window(cutoff)
            launch_gate.require_live(peer)
            created = probe.create(target, binding, [], dry_run=False)
            if after_binding_create is not None:
                after_binding_create()
            live = verify_activation(target, operation, incarnation, observer, binding, gate)
            if live != launch_gate.resource_stamp(created):
                raise ValueError("Launcher RoleBinding changed after creation")
            wait_for_launcher_create(target, operation, peer, cutoff)
            launch_gate.require_in_window(cutoff)
            launch_gate.require_live(peer)
            gate["activation"] = {**live, "verifiedAt": launch_gate.utc_now()}
            receipt.pop("failure", None)
            receipt["outcome"] = "configured"
            checkpoint("activation-verified")
            launch_gate.require_in_window(cutoff)
            launch_gate.require_live(peer)
        except (Exception, KeyboardInterrupt) as error:
            safe = failure.evidence(error, "delegation-launch-gate", "dependency-failure")
            if isinstance(error, withdrawal_audit.AuditProofError):
                safe["reason"] = str(error)
            receipt.update(outcome="failed", failure=safe)
            launch_gate.record(path, receipt)
            raise failure.Failure(safe) from None
    return launch_gate.handoff(receipt, ready=True)


def configure_recorded(
    target: DelegationTarget,
    operation: Operation | None,
    incarnation: str,
    *,
    readiness_fd: int | None = None,
    after_binding_create: Callable[[], None] | None = None,
) -> dict:
    if operation and operation.launch_window_seconds is not None:
        if not isinstance(target, RegisteredKindTarget):
            raise ValueError("Launch gate requires the exact registered target")
        return configure_launch_gate(
            target, operation, incarnation, readiness_fd, after_binding_create
        )
    attempt = operation.launcher if operation else "base"
    descriptor, filename = tempfile.mkstemp(
        prefix=f"{target.name}.delegation-configure-{attempt}-",
        suffix=".json",
        dir=target.directory,
    )
    os.close(descriptor)
    path = Path(filename)
    receipt = {
        **identity(target),
        "incarnation": incarnation,
        "operationDigest": operation.digest if operation else None,
        **observer_handoff(operation),
        "lastCompletedPhase": "target-verified",
        "outcome": "running",
    }
    if isinstance(target, RegisteredKindTarget):
        receipt["providerRevision"] = target.provider_revision

    def checkpoint(phase: str) -> None:
        receipt["lastCompletedPhase"] = phase
        minimal_network.save_receipt(path, receipt)

    checkpoint("target-verified")
    try:
        configure(target, operation, checkpoint=checkpoint)
        receipt["outcome"] = "configured"
        checkpoint("completion")
    except (Exception, KeyboardInterrupt) as error:
        safe = failure.evidence(error, "delegation-configure", "dependency-failure")
        receipt.update(outcome="failed", failure=safe)
        minimal_network.save_receipt(path, receipt)
        raise failure.Failure(safe) from None
    return receipt


def withdrawal_path(target: DelegationTarget, operation: Operation) -> Path:
    return target.directory / f"{target.name}.delegation-withdraw-{operation.launcher}.json"


def attempt_bindings(target: DelegationTarget, operation: Operation) -> list[dict]:
    return [
        item
        for item in render(target, operation)
        if item["kind"] == "RoleBinding"
        and item["metadata"]["labels"][OWNER_LABEL] == operation.launcher
    ]


def withdrawal_job(target: DelegationTarget, operation: Operation) -> dict:
    job = attempt_job(target, operation)
    uid = job["metadata"]["uid"] if job else None
    status = job.get("status", {}) if job else {}
    if job and (
        status.get("active", 0)
        or status.get("terminating", 0)
        or any((status.get("uncountedTerminatedPods") or {}).values())
        or not any(
            condition["type"] in {"Complete", "Failed"} and condition["status"] == "True"
            for condition in status.get("conditions", [])
        )
    ):
        raise ValueError("Attempt must be unused or terminal before withdrawal")
    pods = json.loads(kube(target, ["-n", operation.namespace, "get", "pods", "-o", "json"]))[
        "items"
    ]
    pod_uids = []
    for pod in pods:
        meta = pod["metadata"]
        owned = uid is not None and any(
            owner.get("controller") is True
            and (owner.get("apiVersion"), owner.get("kind"), owner.get("name"), owner.get("uid"))
            == ("batch/v1", "Job", operation.name, uid)
            for owner in meta.get("ownerReferences", [])
        )
        if not owned and meta.get("labels", {}).get(ATTEMPT_LABEL) != operation.launcher:
            continue
        if (
            not owned
            or meta.get("deletionTimestamp")
            or pod["status"].get("phase") not in {"Succeeded", "Failed"}
        ):
            raise ValueError("Attempt Pods are still active or their ownership is incomplete")
        pod_uids.append(meta["uid"])
    return {"jobUID": uid, "podUIDs": sorted(pod_uids)}


def delete_attempt_binding(target: DelegationTarget, item: dict) -> None:
    _, name, ns = reference(item)
    path = f"/apis/{item['apiVersion']}/namespaces/{ns}/rolebindings/{name}"
    runtime.command(
        target,
        [
            "kubectl",
            "--kubeconfig",
            str(target.path("kubeconfig")),
            "--context",
            target.context,
            "--request-timeout=30s",
            "delete",
            "--raw",
            path,
            "-f",
            "-",
        ],
        input_data=json.dumps(
            {
                "apiVersion": "v1",
                "kind": "DeleteOptions",
                "preconditions": {key: item["metadata"][key] for key in ("uid", "resourceVersion")},
            }
        ).encode(),
    )


WITHDRAWAL_PHASES = (
    "attempt-verified",
    "launcher-revoked",
    "execution-rechecked",
    "bindings-removed",
    "completion",
)


def read_withdrawal(path: Path, own: dict, binding_names: set[str]) -> dict | None:
    try:
        receipt = json.loads(read_bounded(path))
    except FileNotFoundError:
        return None
    if not isinstance(receipt, dict):
        raise ValueError("Invalid withdrawal receipt")
    phase = receipt.get("lastCompletedPhase")
    uids = receipt.get("resourceUIDs")
    job_uid = receipt.get("jobUID")
    pod_uids = receipt.get("podUIDs")
    pods_pending = phase == "launcher-revoked" and job_uid is not None and pod_uids is None
    if (
        receipt.keys()
        != own.keys()
        | {"lastCompletedPhase", "outcome", "resourceUIDs", "jobUID", "podUIDs"}
        | ({"version", "reason", "auditInterval"} if "version" in receipt else set())
        or any(receipt.get(key) != value for key, value in own.items())
        or phase not in WITHDRAWAL_PHASES
        or receipt.get("outcome") != ("withdrawn" if phase == "completion" else "withdrawing")
        or not isinstance(uids, dict)
        or not uids
        or not uids.keys() <= binding_names
        or any(not isinstance(uid, str) or not uid for uid in uids.values())
        or (job_uid is not None and (not isinstance(job_uid, str) or not job_uid))
        or (
            not pods_pending
            and (
                not isinstance(pod_uids, list)
                or any(not isinstance(uid, str) or not uid for uid in pod_uids)
            )
        )
        or (job_uid is None and pod_uids)
        or (
            "version" in receipt
            and (
                phase not in WITHDRAWAL_PHASES[2:]
                or withdrawal_audit.closure_interval(receipt) is None
            )
        )
    ):
        raise ValueError("Withdrawal receipt does not match the reviewed attempt and target")
    return receipt


def verify_gated_withdrawal(
    target: RegisteredKindTarget, operation: Operation, incarnation: str, present: dict
) -> dict:
    duration = operation.launch_window_seconds
    if duration is None:
        return {}
    receipt = launch_gate.read(
        launch_gate.receipt_path(target, operation),
        gate_identity(target, operation, incarnation),
        duration,
    )
    if receipt is None:
        raise ValueError("Withdrawal requires the original gated attempt receipt")
    gate = receipt["launchGate"]
    observer_key = ("RoleBinding", operation.observer_binding, operation.namespace)
    if "observerBinding" in gate and (
        launch_gate.cutoff(gate["observerBinding"], duration) != gate["cutoff"]
        or (
            observer_key in present
            and launch_gate.resource_stamp(present[observer_key]) != gate["observerBinding"]
        )
    ):
        raise ValueError("The original observer RoleBinding or cutoff changed")
    launcher_key = ("RoleBinding", operation.launcher, operation.namespace)
    if launcher_key in present:
        if "activationIntent" not in gate:
            raise ValueError("Launcher RoleBinding has no recorded activation intent")
        _, launcher, _ = gate_objects(target, operation)
        intended = verify_gate_intent(operation, incarnation, launcher, gate)
        verify_launcher_binding(present[launcher_key], intended, gate)
    return gate


def verify_audited_admission(
    target: RegisteredKindTarget, operation: Operation, gate: dict, incarnation: str
) -> None:
    """Verify the original marker is closed or still enforces the fixed cutoff."""
    try:
        verify_gate_target(target, operation, incarnation)
        _, _, controls = gate_objects(target, operation)
        fixed = gate_policy(target, operation, gate["cutoff"])
        marker_key = reference(fixed)
        inspect(
            target,
            [
                item
                for item in controls
                if reference(item) != marker_key
                and item["kind"]
                in {"ValidatingAdmissionPolicy", "ValidatingAdmissionPolicyBinding"}
            ],
        )
        live = database_runtime.inventory(target, [fixed]).get(marker_key)
        if live is None:
            raise withdrawal_audit.AuditProofError("The original marker policy is missing")
        if "admissionMayOpen" in gate:
            if (
                not isinstance(opening := gate["admissionMayOpen"], dict)
                or not opening.get("markerPolicyUID")
                or opening["markerPolicyUID"] != live["metadata"]["uid"]
            ):
                raise withdrawal_audit.AuditProofError(
                    "The original marker policy identity changed"
                )
            closed = next(item for item in controls if reference(item) == marker_key)
            if canonical_policy(fixed["kind"], live["spec"]) == canonical_policy(
                closed["kind"], closed["spec"]
            ):
                check_document(closed, live)
                return
        elif "activationIntent" not in gate:
            raise withdrawal_audit.AuditProofError(
                "The original marker opening checkpoint is missing"
            )
        check_document(fixed, live)
    except withdrawal_audit.AuditProofError:
        raise
    except (OSError, ValueError, KeyError, TypeError):
        raise withdrawal_audit.AuditProofError(
            "Reviewed delegation admission or target identity drifted"
        ) from None


def _unresolved_audit(reason: str, uid: object) -> launch_gate.UnresolvedSubmission:
    if withdrawal_audit.audit._is_uid(uid):
        reason += f"; reconcile recorded Job UID {uid}"
    return launch_gate.UnresolvedSubmission(f"{reason}; retain exact-name observation")


def withdraw(
    target: DelegationTarget,
    operation: Operation,
    incarnation: str,
    *,
    after_disposition: Callable[[dict], None] | None = None,
) -> dict:
    """Revoke the reviewed attempt bindings under the caller's provider lock."""
    path = withdrawal_path(target, operation)
    own = {
        **identity(target),
        "incarnation": incarnation,
        "operationDigest": operation.digest,
        **observer_handoff(operation),
    }
    desired = attempt_bindings(target, operation)
    binding_names = {
        reference(item): "/".join(part for part in reference(item) if part) for item in desired
    }
    receipt = read_withdrawal(path, own, set(binding_names.values()))
    present = database_runtime.inventory(target, desired)
    for item in desired:
        actual = present.get(reference(item))
        if actual is not None:
            check_document(item, actual, type_checked=False)
    gate = (
        verify_gated_withdrawal(target, operation, incarnation, present)
        if isinstance(target, RegisteredKindTarget)
        else {}
    )
    activation_intended = "activationIntent" in gate
    may_have_opened = activation_intended or "admissionMayOpen" in gate or "readiness" in gate
    audited_target = (
        target
        if isinstance(target, RegisteredKindTarget)
        and (target.delegation_audit_policy or "auditStart" in gate)
        and may_have_opened
        else None
    )
    uids = {binding_names[key]: item["metadata"]["uid"] for key, item in present.items()}
    if receipt is not None and any(
        receipt["resourceUIDs"].get(key) != uid for key, uid in uids.items()
    ):
        raise ValueError("Attempt RoleBinding was replaced after withdrawal began")
    closed = receipt is not None and "version" in receipt
    if closed and receipt is not None:
        if audited_target is None:
            raise ValueError("Withdrawal disposition requires the original audited target")
        withdrawal_audit.verify_receipt(audited_target, operation, gate, receipt["auditInterval"])
    if receipt is not None and receipt["outcome"] == "withdrawn":
        if present:
            raise ValueError("Withdrawn attempt bindings reappeared")
        if (
            (activation_intended or audited_target is not None)
            and receipt["jobUID"] is None
            and not closed
        ):
            raise launch_gate.UnresolvedSubmission("Gated Job submission remains unresolved")
        return receipt
    if receipt is None:
        if not present:
            raise ValueError("No reviewed attempt bindings exist to withdraw")
        receipt = {
            **own,
            **(
                {"jobUID": None, "podUIDs": []}
                if audited_target is not None
                else withdrawal_job(target, operation)
            ),
            "resourceUIDs": uids,
            "lastCompletedPhase": "attempt-verified",
            "outcome": "withdrawing",
        }
        launch_gate.record(path, receipt)

    def checkpoint(phase: str) -> None:
        if WITHDRAWAL_PHASES.index(phase) >= WITHDRAWAL_PHASES.index(receipt["lastCompletedPhase"]):
            receipt["lastCompletedPhase"] = phase
            launch_gate.record(path, receipt)

    launcher_key = "RoleBinding", operation.launcher, operation.namespace
    if launcher_key in present:
        delete_attempt_binding(target, present[launcher_key])
        launcher_binding = next(item for item in desired if reference(item) == launcher_key)
        if database_runtime.inventory(target, [launcher_binding]):
            raise ValueError("Launcher binding withdrawal is incomplete; inspect and retry")
    launcher = probe.as_account(operations_namespace(target), operation.launcher)
    with runtime.deadline(20):
        while probe.allowed(target, launcher, "create", "jobs.batch", operation.namespace):
            time.sleep(1)
    checkpoint("launcher-revoked")
    if audited_target is not None and not closed:
        if withdrawal_audit.audit._is_uid(gate.get("jobUID")) and receipt["jobUID"] is None:
            receipt.update(jobUID=gate["jobUID"], podUIDs=None)
            launch_gate.record(path, receipt)
        try:
            verify_audited_admission(audited_target, operation, gate, incarnation)
            proof = withdrawal_audit.finish(audited_target, operation, gate)
            verify_audited_admission(audited_target, operation, gate, incarnation)
        except (ValueError, OSError) as error:
            reason = (
                str(error)
                if isinstance(error, withdrawal_audit.AuditProofError)
                else "Native audit proof could not be durably recorded"
            )
            raise _unresolved_audit(reason, receipt["jobUID"]) from None
        if proof.accepted:
            recorded = receipt["jobUID"] or gate.get("jobUID")
            if len(proof.accepted) != 1 or recorded not in (None, *proof.accepted):
                raise _unresolved_audit("Native audit has conflicting accepted Job UIDs", recorded)
            if receipt["jobUID"] is None:
                receipt.update(jobUID=proof.accepted[0], podUIDs=None)
                launch_gate.record(path, receipt)
        if proof.unresolved:
            raise _unresolved_audit(proof.unresolved, receipt["jobUID"])
        if receipt["jobUID"] is not None and not proof.accepted:
            raise _unresolved_audit(
                "Native audit does not corroborate the recorded acceptance", receipt["jobUID"]
            )
        if receipt["jobUID"] is None:
            if withdrawal_job(target, operation) != {"jobUID": None, "podUIDs": []}:
                raise _unresolved_audit("Live Job conflicts with the native audit closure", None)
            receipt.update(
                version=withdrawal_audit.WITHDRAWAL_VERSION,
                reason=withdrawal_audit.CLOSED_REASON,
                auditInterval=proof.interval,
            )
            checkpoint("execution-rechecked")
            closed = True
        else:
            try:
                live = attempt_job(target, operation)
            except ValueError:
                live = None
            if live is None or live["metadata"]["uid"] != receipt["jobUID"]:
                raise _unresolved_audit(
                    "The recorded accepted Job differs or is missing", receipt["jobUID"]
                )

    if (
        receipt["jobUID"] is None
        and not closed
        and (activation_intended or receipt["lastCompletedPhase"] == "launcher-revoked")
    ):
        # An already-authorized create can finish after revocation. Pin its UID
        # before checking whether it is terminal, so a retry refuses a replacement.
        late_job = attempt_job(target, operation)
        if late_job is not None:
            receipt.update(
                jobUID=late_job["metadata"]["uid"],
                podUIDs=None,
                lastCompletedPhase="launcher-revoked",
            )
            launch_gate.record(path, receipt)
    observed = withdrawal_job(target, operation)
    if receipt["jobUID"] != observed["jobUID"] or (
        receipt["podUIDs"] is not None and receipt["podUIDs"] != observed["podUIDs"]
    ):
        raise ValueError("Reviewed Job or Pod identity changed after withdrawal began")
    if activation_intended and observed["jobUID"] is None and not closed:
        raise launch_gate.UnresolvedSubmission(
            "Gated Job submission remains unresolved; retain exact-name observation"
        )
    receipt.update(observed)
    checkpoint("execution-rechecked")
    observer_key = "RoleBinding", operation.observer_binding, operation.namespace
    if observer_key in present:
        if closed and after_disposition is not None:
            after_disposition(deepcopy(receipt))
        delete_attempt_binding(target, present[observer_key])
    if database_runtime.inventory(target, desired):
        raise ValueError("Attempt binding withdrawal is incomplete; inspect and retry")
    checkpoint("bindings-removed")
    # Requests authorized before revocation can still complete. Retain the
    # reviewed admission and runtime controls for the provider's retirement.
    if withdrawal_job(target, operation) != observed:
        raise ValueError("Attempt changed during withdrawal; inspect its outcome before retrying")
    receipt["outcome"] = "withdrawn"
    checkpoint("completion")
    return receipt


def qualification_operation(
    target: DelegationTarget,
    image: str,
    *,
    observer: dict | None = None,
    name: str = "delegation-job-probe",
    launch_window_seconds: int | None = None,
) -> Operation:
    return load_operation(
        target,
        {
            "namespace": (
                namespaces(target)[1]
                if isinstance(target, RegisteredKindTarget)
                and target.delegation_audit_policy is not None
                and launch_window_seconds is not None
                else namespaces(target)[0]
            ),
            "name": name,
            "deadlineSeconds": 90,
            **(
                {"target": target.reviewed_identity()}
                if isinstance(target, RegisteredKindTarget)
                else {}
            ),
            **({"observer": observer} if observer else {}),
            **(
                {"launchWindowSeconds": launch_window_seconds}
                if launch_window_seconds is not None
                else {}
            ),
            "podSpec": {
                "securityContext": {"runAsUser": 65532, "runAsGroup": 65532},
                "containers": [
                    {
                        "name": "probe",
                        "image": image,
                        "command": ["python", "-I", "-c", "pass"],
                        "env": [
                            {"name": "FIRST", "value": "control"},
                            {"name": "NEXT", "value": "$(FIRST)"},
                        ],
                        "resources": {
                            "requests": {"cpu": "50m", "memory": "64Mi"},
                            "limits": {"cpu": "100m", "memory": "64Mi"},
                        },
                        "securityContext": {"readOnlyRootFilesystem": True},
                    }
                ],
            },
        },
    )


def worker_headroom(target: Target, database: dict, network: dict) -> dict:
    fixture_uids = {item["uid"] for item in network["fixturePods"].values()}
    cilium = network["controllerPods"]
    controllers = database["controllerPods"]
    deployment_namespaces = {
        "cert-manager": "cert-manager",
        "cert-manager-cainjector": "cert-manager",
        "cert-manager-webhook": "cert-manager",
        "cnpg-controller-manager": "cnpg-system",
        "barman-cloud": "cnpg-system",
    }
    found = minimal_network.foundation(
        target,
        {key.split("/")[0] for key in cilium},
        fixture_uids,
        network["networkSelection"],
        additional={
            ("Deployment", key, deployment_namespaces[key]): item["deploymentUID"]
            for key, item in controllers.items()
        },
    )
    if found != network["foundation"]:
        raise ValueError("Disposable foundation changed since the predecessor qualification")
    expected = fixture_uids | {item["uid"] for item in [*controllers.values(), *cilium.values()]}
    pods = minimal_network.list_resources(target, "pods")
    observed = {item["metadata"]["uid"] for item in pods}
    if (
        not expected <= observed
        or len(observed - expected) != len(found["podInventory"])
        or any(
            item["metadata"].get("deletionTimestamp") or item["status"].get("phase") != "Running"
            for item in pods
        )
    ):
        raise ValueError("Resident Pod inventory changed since database qualification")
    worker = target.name + "-worker"
    active = [pod_bounds(item["spec"]) for item in pods if item["spec"].get("nodeName") == worker]
    # Provisioning can overlap a claim consumer's start. Two probe Pods may
    # overlap during locking. Charge both probe Pods and the helper together.
    cpu = 125 + sum(item["effectiveRequests"]["cpu"] for item in active)
    memory = 192 * 1024**2 + sum(item["effectiveLimits"]["memory"] for item in active)
    limit = envelope(load_profile(name=target.profile)["nodes"]["worker"])
    if cpu > limit["cpuMillicores"] or memory > limit["memoryBytes"]:
        raise ValueError("Retained proof exceeds the existing worker envelope")
    return {"workerCpuRequestsMillicores": cpu, "workerMemoryLimitsBytes": memory}


def exact_receipt(target: DelegationTarget, suffix: str, artifact: dict, incarnation: str) -> dict:
    path = target.directory / f"{target.name}.{suffix}-qualification.json"
    value = json.loads(read_bounded(path, 1024**2))
    if (
        any(value.get(key) != field for key, field in identity(target).items())
        or any(
            value.get(key) != artifact[key]
            for key in ("artifactDigest", "sourceProvenance", "nodeImage", "toolVersions")
        )
        or value.get("incarnation") != incarnation
        or value.get("outcome") != "qualified"
        or value.get("lastCompletedPhase") != "completion"
    ):
        raise ValueError("Exact successful predecessor qualification receipt required")
    return value


def probe_images() -> tuple[str, str]:
    from .storage import PROBE_IMAGE

    return PROBE_IMAGE, database_assets.selection()["images"]["kind-helper"]


def verify_storage_helper(target: DelegationTarget, database: dict) -> None:
    expected = database["storageDriver"]
    actual = json.loads(
        kube(
            target,
            [
                "-n",
                "local-path-storage",
                "get",
                "configmap",
                "local-path-config",
                "-o",
                "json",
            ],
        )
    )
    if (
        actual["metadata"].get("deletionTimestamp")
        or actual["metadata"]["uid"] != expected.get("configurationUID")
        or host_admission.digest(actual["data"]) != expected.get("configurationDigest")
    ):
        raise ValueError("The qualified local-path helper configuration changed")


def verify_attempt_observer(
    target: DelegationTarget,
    operation: Operation,
    foreign: str,
    incarnation: str,
    receipt: dict,
    publish: Callable[[str], None],
) -> None:
    """Prove native observation and withdrawal using the same Job and UID."""
    with failure.phase("authorization-and-admission", "dependency-failure"):
        controls = probe.prove(target, operation, foreign)
        receipt["nativeControls"] = controls
        probe.prove_observer_scope(target, operation, foreign)
        proof = probe.run_job(target, operation)
        controls["neutralJob"] = proof
        publish("authorization-and-admission")
    with failure.phase("attempt-withdrawal", "dependency-failure"):
        withdrawal = withdraw(target, operation, incarnation)
        probe.prove_observer_revoked(target, operation)
        if withdrawal["jobUID"] != proof["jobUID"]:
            raise ValueError("Withdrawal did not retain the observer's exact Job identity")
        controls["attemptWithdrawal"] = {
            "jobUID": proof["jobUID"],
            "launcherCreateRevoked": True,
            "observerAccessRevoked": True,
        }
        publish("attempt-withdrawal")


def qualify(target: Target, request: dict, host_id: str) -> dict:
    from .storage import qualify_storage

    if not target.consumer.startswith("qual-"):
        raise ValueError("Demo delegation qualification requires a disposable qual- target")
    with runtime.deadline(900), minimal_bootstrap.network_operation(target):
        cold, journals = minimal_bootstrap.network_bootstrap(
            target, request, host_id, retained_growth_bytes=host_admission.GIB
        )
        incarnation = runtime.incarnation(target)
        database = exact_receipt(target, "database", cold, incarnation)
        network = exact_receipt(target, "network", cold, incarnation)
        if (
            database.get("installedDatabaseControllersQualified") is not True
            or network.get("installedNetworkQualified") is not True
            or database.get("networkReceiptDigest") != host_admission.digest(network)
            or runtime.read_readiness(target) != network["nodeAllocatable"]
        ):
            raise ValueError("Predecessor installed evidence is incomplete or changed")
        images = probe_images()
        foreign = f"{target.consumer}-demo-foreign-control"
        observer_account = "delegation-job-observer"
        operation = qualification_operation(
            target,
            images[0],
            observer={"kind": "ServiceAccount", "name": observer_account, "namespace": foreign},
        )
        cached = minimal_network.staged_images(
            target, journals, {"control-plane": [], "worker": list(images)}
        )
        bounds = worker_headroom(target, database, network)
        spaces = [*render_namespaces(target), resource("Namespace", foreign, None)]
        if database_runtime.inventory(
            target, [*spaces, *render(target, operation)]
        ) or minimal_network.list_resources(target, "persistentvolumeclaims,persistentvolumes"):
            raise ValueError(
                "Existing demo fixtures or retained claims refuse disposable qualification"
            )
        path = minimal_network.reserve_receipt(target, capability="delegation")
        receipt = {
            **identity(target),
            **{
                key: cold[key]
                for key in ("artifactDigest", "sourceProvenance", "nodeImage", "toolVersions")
            },
            "incarnation": incarnation,
            "databaseReceiptDigest": host_admission.digest(database),
            "operationDigest": operation.digest,
            **observer_handoff(operation),
            "namespaceRoles": list(namespaces(target)),
            "cachedImages": cached,
            "hostAdmission": cold["networkAdmission"],
            "resourceEnvelope": bounds,
            "lastCompletedPhase": "predecessor",
            "outcome": "running",
            "installedDelegationQualified": False,
            "installedAcceptance": False,
        }

        def publish(phase: str) -> None:
            receipt["lastCompletedPhase"] = phase
            minimal_network.save_receipt(path, receipt)

        publish("predecessor")
        try:
            with failure.phase("delegation", "dependency-failure"):
                install_group(target, spaces)
                sentinel = probe.create(
                    target,
                    resource("ConfigMap", "unrelated", foreign, data={"marker": "unchanged"}),
                    [],
                    dry_run=False,
                )
                probe.create(
                    target,
                    resource(
                        "ServiceAccount",
                        observer_account,
                        foreign,
                        automountServiceAccountToken=False,
                    ),
                    [],
                    dry_run=False,
                )
                configure(target, operation)
                publish("delegation")
            verify_attempt_observer(target, operation, foreign, incarnation, receipt, publish)
            with failure.phase("retained-filesystem", "dependency-failure"):
                minimal_network.disk_floor(request, host_id, cold["networkAdmission"])
                verify_storage_helper(target, database)
                receipt["retainedFilesystem"] = qualify_storage(target, operation.namespace)
                publish("retained-filesystem")
            with failure.phase("completion", "identity-mismatch"):
                observed = json.loads(
                    kube(target, ["-n", foreign, "get", "configmap", "unrelated", "-o", "json"])
                )
                if (
                    observed["metadata"]["uid"] != sentinel["metadata"]["uid"]
                    or observed["metadata"]["resourceVersion"]
                    != sentinel["metadata"]["resourceVersion"]
                    or observed["data"] != sentinel["data"]
                    or runtime.incarnation(target) != incarnation
                    or host_observation.host_id() != host_id
                    or minimal_bootstrap.source_digest() != cold["artifactDigest"]
                ):
                    raise ValueError("Unrelated resource, target identity or source changed")
                inspect(target, render(target))
                receipt["finalHostDiskFreeBytes"] = minimal_network.disk_floor(
                    request, host_id, cold["networkAdmission"]
                )
                receipt["toolingEvidence"] = minimal_bootstrap.tooling_metrics(request)
                receipt["unrelatedConfigMapUID"] = observed["metadata"]["uid"]
                receipt.update(outcome="qualified", installedDelegationQualified=True)
                publish("completion")
            return receipt
        except (Exception, KeyboardInterrupt) as error:
            safe = failure.evidence(error, "delegation-qualification", "dependency-failure")
            receipt.update(outcome="failed", failure=safe)
            minimal_network.save_receipt(path, receipt)
            raise failure.Failure(safe) from None


def preview(target: DelegationTarget, action: str, operation: Operation | None) -> dict:
    objects = (
        attempt_bindings(target, operation)
        if action == "withdraw" and operation
        else render(target, operation)
    )
    return {
        **identity(target),
        "action": action,
        "execution": "not-performed",
        "workloadNamespaces": list(namespaces(target)),
        "operationsNamespace": operations_namespace(target),
        "operation": {
            "name": operation.name,
            "digest": operation.digest,
            "namespace": operation.namespace,
            "launcher": operation.launcher,
            **({"target": operation.target} if operation.target is not None else {}),
            **(
                {"launchWindowSeconds": operation.launch_window_seconds}
                if operation.launch_window_seconds is not None
                else {}
            ),
            **observer_handoff(operation),
        }
        if operation
        else None,
        "resources": [reference(item) for item in objects],
        "workerProbeImages": (
            list(probe_images()[:1] if isinstance(target, RegisteredKindTarget) else probe_images())
            if action == "qualify"
            else []
        ),
        "installedAcceptance": False,
    }


def observer_handoff(operation: Operation | None) -> dict:
    if operation and operation.observer:
        return {
            "observer": {"subject": operation.observer, "roleBinding": operation.observer_binding}
        }
    return {}


def operate(
    target: DelegationTarget,
    action: str,
    operation: Operation | None,
    incarnation: str,
) -> dict:
    if action == "configure":
        return configure_recorded(target, operation, incarnation)
    if action == "withdraw" and operation is not None:
        return withdraw(target, operation, incarnation)
    if action != "health":
        raise ValueError("Select a delegation action and its reviewed operation when required")
    check_prerequisites(target)
    if operation and operation.launch_window_seconds is not None:
        if not isinstance(target, RegisteredKindTarget):
            raise ValueError("Launch gate requires the exact registered target")
        receipt = launch_gate.read(
            launch_gate.receipt_path(target, operation),
            gate_identity(target, operation, incarnation),
            operation.launch_window_seconds,
        )
        if receipt is None or "activationIntent" not in receipt["launchGate"]:
            raise ValueError("Launch gate has no recorded activation intent")
        gate = receipt["launchGate"]
        observer, launcher, _ = gate_objects(target, operation)
        binding = verify_gate_intent(operation, incarnation, launcher, gate)
        verify_activation(target, operation, incarnation, observer, binding, gate)
    else:
        inspect(target, render(target, operation))
    return {
        **identity(target),
        "incarnation": incarnation,
        "outcome": "observed",
        "operationDigest": operation.digest if operation else None,
        **observer_handoff(operation),
    }


def qualify_registered(target: RegisteredKindTarget, incarnation: str) -> dict:
    """Exercise the neutral delegation fixture on a registered disposable baseline."""
    if not target.consumer.startswith("qual-"):
        raise ValueError("Demo delegation qualification requires a disposable qual- target")
    foreign = f"{target.consumer}-demo-foreign-control"
    observer = {"kind": "ServiceAccount", "name": "delegation-job-observer", "namespace": foreign}
    image = probe_images()[0]
    operation = qualification_operation(target, image, observer=observer)
    observer_account = resource(
        "ServiceAccount", observer["name"], foreign, automountServiceAccountToken=False
    )
    storage_class = database_assets.storage_class(target)
    storage_reference = reference(storage_class)
    fixtures = [*render_namespaces(target), resource("Namespace", foreign, None)]
    # The five audited cases can spend 450 seconds waiting for serial cutoffs.
    # Leave room for setup, API checks and durable withdrawal around the windows.
    with runtime.deadline(900):
        existing = database_runtime.inventory(
            target, [storage_class, *fixtures, *render(target, operation)]
        )
        retained = existing.pop(storage_reference, None)
        if existing:
            raise ValueError("Existing demo fixtures refuse disposable qualification")
        retained_uid = None
        if retained is None:
            fixtures.insert(0, storage_class)
        else:
            check_retained_storage_class(storage_class, retained)
            retained_uid = retained["metadata"].get("uid")
            if not isinstance(retained_uid, str) or not retained_uid:
                raise ValueError("Provider local-retained StorageClass has no verified UID")
        path = minimal_network.reserve_receipt(target, capability="delegation")
        receipt = {
            **identity(target),
            "providerRevision": target.provider_revision,
            "incarnation": incarnation,
            "operationDigest": operation.digest,
            **observer_handoff(operation),
            "workerProbeImage": image,
            "namespaceRoles": list(namespaces(target)),
            "outcome": "running",
            "installedAttemptObserverQualified": False,
            "installedAcceptance": False,
        }

        def publish(phase: str) -> None:
            receipt["lastCompletedPhase"] = phase
            minimal_network.save_receipt(path, receipt)

        publish("target-verified")
        try:
            with failure.phase("delegation", "dependency-failure"):
                install_group(target, fixtures)
                probe.create(target, observer_account, [], dry_run=False)
                configure_recorded(target, operation, incarnation)
                publish("delegation")
            verify_attempt_observer(target, operation, foreign, incarnation, receipt, publish)
            with failure.phase("launch-gate", "dependency-failure"):
                gated, interrupted, delayed = [
                    qualification_operation(
                        target, image, observer=observer, name=name, launch_window_seconds=120
                    )
                    for name in (
                        "delegation-gated-job",
                        "delegation-gated-interrupt",
                        "delegation-gated-delay",
                    )
                ]
                audit_attempts = (
                    (
                        qualification_operation(
                            target,
                            image,
                            observer=observer,
                            name="delegation-audit-late",
                            launch_window_seconds=45,
                        ),
                        qualification_operation(
                            target,
                            image,
                            observer=observer,
                            name="delegation-audit-pending",
                            launch_window_seconds=45,
                        ),
                    )
                    if target.delegation_audit_policy
                    else None
                )
                receipt["launchGate"] = probe.prove_launch_gate(
                    target,
                    gated,
                    (interrupted, delayed),
                    configure_recorded,
                    withdraw,
                    audit_attempts=audit_attempts,
                )
                publish("launch-gate")
            with failure.phase("completion", "identity-mismatch"):
                inspect(target, render(target))
                live = json.loads(kube(target, ["get", "namespace", "kube-system", "-o", "json"]))
                if live["metadata"]["uid"] != incarnation:
                    raise ValueError("Registered kind UID changed during delegation qualification")
                if retained_uid is not None:
                    current = database_runtime.inventory(target, [storage_class]).get(
                        storage_reference
                    )
                    if current is None or current["metadata"].get("uid") != retained_uid:
                        raise ValueError(
                            "Provider local-retained StorageClass changed during qualification"
                        )
                    check_retained_storage_class(storage_class, current)
                    receipt["reusedStorageClass"] = {
                        "name": storage_class["metadata"]["name"],
                        "uid": retained_uid,
                    }
                receipt.update(outcome="qualified", installedAttemptObserverQualified=True)
                publish("completion")
            return receipt
        except (Exception, KeyboardInterrupt) as error:
            safe = failure.evidence(error, "delegation-qualification", "dependency-failure")
            receipt.update(outcome="failed", failure=safe)
            minimal_network.save_receipt(path, receipt)
            raise failure.Failure(safe) from None


def registered_main() -> int:
    """Run the capability with the registered kind launcher's lock held."""
    cancelled = Event()
    try:
        (
            action,
            consumer,
            cluster,
            registration,
            revision,
            evidence,
            config,
            uid,
            reviewed,
            *audit,
        ) = sys.argv[1:]
        docker_host, policy = audit or ("", "")
        target = RegisteredKindTarget(
            consumer,
            cluster,
            registration=registration,
            kube_system_uid=uid,
            provider_revision=revision,
            evidence=Path(evidence),
            kubeconfig=Path(config),
            docker_host=docker_host,
            delegation_audit_policy=Path(policy) if policy else None,
        )
        operation = (
            load_operation(target, json.loads(read_bounded(Path(reviewed)))) if reviewed else None
        )
        # The Bash launcher acquires the target lock on descriptor 9.
        with runtime.registered_operation(9, cancelled), redirect_stdout(sys.stderr):
            if action == "qualify" and operation is None:
                result = qualify_registered(target, uid)
            else:
                with runtime.deadline(240):
                    if action == "configure" and operation and operation.launch_window_seconds:
                        result = configure_recorded(
                            target, operation, uid, readiness_fd=launch_gate.READINESS_FD
                        )
                    else:
                        result = operate(target, action, operation, uid)
        if not cancelled.is_set():
            print(json.dumps(result, indent=2))
            return 0
    except failure.Failure as error:
        print(json.dumps({"failure": error.evidence}), file=sys.stderr)
    except (OSError, TypeError, KeyError, json.JSONDecodeError):
        print("Demo delegation refused or incomplete. Private details withheld.", file=sys.stderr)
    except ValueError as error:
        print(f"Demo delegation refused or incomplete. {error}", file=sys.stderr)
    except KeyboardInterrupt:
        if not cancelled.is_set():
            raise
    if cancelled.is_set():
        print(
            "Registered delegation cancelled. Inspect the private delegation evidence.",
            file=sys.stderr,
        )
        return 143
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("configure", "health", "qualify", "job", "withdraw"))
    parser.add_argument("--consumer", required=True)
    parser.add_argument("--docker-context")
    parser.add_argument("--state-root", type=Path)
    parser.add_argument("--https-port", type=int)
    parser.add_argument("--registered-cluster", help="render for the exact kind-baseline name")
    parser.add_argument("--operation", type=Path)
    parser.add_argument("--request", type=Path)
    parser.add_argument("--host-id")
    parser.add_argument("--confirm-target")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        target: DelegationTarget
        if args.registered_cluster:
            if any(
                (args.execute, args.docker_context, args.state_root, args.https_port is not None)
            ):
                raise ValueError("Use the registered-kind lifecycle for live delegation")
            target = RegisteredKindTarget(args.consumer, args.registered_cluster)
        else:
            if args.docker_context is None or args.state_root is None or args.https_port is None:
                parser.error("supply --docker-context, --state-root and --https-port")
            target = Target(
                args.consumer,
                args.docker_context,
                args.state_root,
                MINIMAL_PROFILE,
                args.https_port,
            )
        operation = (
            load_operation(target, json.loads(read_bounded(args.operation)))
            if args.operation
            else None
        )
        if args.action == "qualify" and (operation or not target.consumer.startswith("qual-")):
            raise ValueError(
                "Qualification uses a disposable qual- target and a built-in neutral attempt"
            )
        if args.action == "withdraw" and operation is None:
            raise ValueError("Withdrawal requires the reviewed operation file")
        if args.action == "job":
            if args.execute or operation is None:
                raise ValueError(
                    "Job rendering requires a reviewed operation file and stays offline"
                )
            result = operation.job()
        elif not args.execute:
            result = preview(target, args.action, operation)
        elif isinstance(target, Target):
            if args.confirm_target != target.name:
                raise ValueError("Explicit confirmation must match the selected owned target")
            if args.action == "qualify":
                if not args.request or not args.host_id:
                    raise ValueError(
                        "Installed qualification requires original admission request and current host ID"
                    )
                result = qualify(target, json.loads(read_bounded(args.request)), args.host_id)
            else:
                with runtime.deadline(240), minimal_bootstrap.network_operation(target):
                    owned = consumer_lifecycle.owned(target, require_ready=False)
                    result = operate(target, args.action, operation, owned["incarnation"])
        else:
            raise ValueError("Use the registered-kind lifecycle for live delegation")
        print(json.dumps(result, indent=2))
        return 0
    except failure.Failure as error:
        print(
            json.dumps(
                {
                    "failure": error.evidence,
                    "receipt": "Inspect the selected target's private delegation receipt.",
                }
            )
        )
    except (OSError, TypeError, KeyError, json.JSONDecodeError):
        print("Demo delegation refused or incomplete. Private details withheld.")
    except ValueError as error:
        print(f"Demo delegation refused or incomplete. {error}")
    return 1
