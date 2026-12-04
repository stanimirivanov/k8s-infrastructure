"""Native impersonated admission, authorization and quota controls for demo delegation."""

from __future__ import annotations

import base64
import http.client
import json
import os
import secrets
import selectors
import socket
import ssl
import subprocess
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, suppress
from contextvars import copy_context
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from urllib.parse import urlencode, urlsplit

from ..... import bootstrap_failure as failure
from .....capabilities.database.qualification import cluster, pvc, uid_delete
from .....capabilities.delegated_argo.policy import resource
from .....local_kind import CommandFailure
from .....runtime.processes import terminate
from ... import runtime
from ...kubernetes import kube
from ...profile import DelegationTarget, RegisteredKindTarget, Target
from ...state import read_bounded
from ..network import owner_uid
from .launch_gate import UnresolvedSubmission
from .policy import (
    ATTEMPT_LABEL,
    CUTOFF_DENIAL,
    RECONCILER,
    ROUTINE_CLAIM_PREFIX,
    ROUTINE_LABEL,
    ROUTINE_RUNTIME,
    Operation,
    namespaces,
    operations_namespace,
    username,
    worker_selector,
)


def as_account(namespace: str, account: str) -> list[str]:
    return [
        "--as=" + username(namespace, account),
        "--as-group=system:authenticated",
        "--as-group=system:serviceaccounts",
        "--as-group=system:serviceaccounts:" + namespace,
    ]


def decision(
    target: DelegationTarget,
    actor: list[str],
    verb: str,
    kind: str,
    namespace: str | None,
    *,
    yes: bool,
    name: str | None = None,
) -> None:
    if allowed(target, actor, verb, kind, namespace, name=name) is not yes:
        raise ValueError("Native demo SubjectAccessReview differs from expected authorization")


def allowed(
    target: DelegationTarget,
    actor: list[str],
    verb: str,
    kind: str,
    namespace: str | None,
    *,
    name: str | None = None,
) -> bool:
    attrs = {"verb": verb, "resource": kind.split(".")[0]}
    if "." in kind:
        attrs["group"] = kind.split(".", 1)[1]
    if "/" in attrs["resource"]:
        attrs["resource"], attrs["subresource"] = attrs["resource"].split("/", 1)
    if namespace:
        attrs["namespace"] = namespace
    if name:
        attrs["name"] = name
    review = {
        "apiVersion": "authorization.k8s.io/v1",
        "kind": "SubjectAccessReview",
        "spec": {
            "user": actor[0].removeprefix("--as="),
            "groups": [group.removeprefix("--as-group=") for group in actor[1:]],
            "resourceAttributes": attrs,
        },
    }
    result = runtime.command(
        target,
        [
            "kubectl",
            "--kubeconfig",
            str(target.path("kubeconfig")),
            "--context",
            target.context,
            "--request-timeout=30s",
            "create",
            "-f",
            "-",
            "-o",
            "json",
        ],
        input_data=json.dumps(review).encode(),
    )
    status = json.loads(result)["status"]
    if status.get("evaluationError"):
        raise ValueError("Native demo SubjectAccessReview had an evaluation error")
    return status["allowed"]


def create(
    target: DelegationTarget, document: dict, actor: list[str], *, dry_run: bool = True
) -> dict:
    raw = kube(
        target,
        [
            *actor,
            "create",
            *(["--dry-run=server"] if dry_run else []),
            "-f",
            "-",
            "-o",
            "json",
        ],
        [document],
    )
    response = json.loads(raw)
    return response["items"][0] if response["kind"] == "List" else response


def denied(
    target: DelegationTarget,
    document: dict,
    actor: list[str],
    expected: tuple[str, str],
    *,
    dry_run: bool = True,
) -> None:
    try:
        create(target, document, actor, dry_run=dry_run)
    except CommandFailure as error:
        if error.denial != expected:
            raise ValueError(
                "Native demo rejection did not come from the expected control"
            ) from None
    else:
        raise ValueError("Native demo negative control was admitted")


def pvc_delete(target: DelegationTarget, item: dict) -> None:
    metadata = item["metadata"]
    namespace, name = metadata["namespace"], metadata["name"]
    current = json.loads(kube(target, ["-n", namespace, "get", "pvc", name, "-o", "json"]))
    if (
        current["metadata"]["uid"] != metadata["uid"]
        or current.get("status", {}).get("phase", "Pending") != "Pending"
        or current["spec"].get("volumeName")
        or current["metadata"].get("annotations", {}).get("volume.kubernetes.io/selected-node")
    ):
        raise ValueError(
            "Quota fixture acquired a binding or changed identity; retained for inspection"
        )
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
            f"/api/v1/namespaces/{namespace}/persistentvolumeclaims/{name}",
            "-f",
            "-",
        ],
        input_data=json.dumps(
            {
                "apiVersion": "v1",
                "kind": "DeleteOptions",
                "preconditions": {
                    "uid": metadata["uid"],
                    "resourceVersion": current["metadata"]["resourceVersion"],
                },
            }
        ).encode(),
    )


def claim(namespace: str, name: str, size: str, **spec) -> dict:
    document = pvc(namespace, name, **spec)
    document["spec"]["resources"]["requests"]["storage"] = size
    return document


def prove_storage(target: DelegationTarget, reconciler: list[str]) -> dict:
    apps, data, support = namespaces(target)
    for ns in (apps, data, support):
        for size in ("1Gi", "4Gi"):
            create(target, claim(ns, ROUTINE_CLAIM_PREFIX + "size-control", size), reconciler)
    for invalid in ("512Mi", "5Gi", "1500Mi"):
        denied(
            target,
            claim(support, ROUTINE_CLAIM_PREFIX + "size-control", invalid),
            reconciler,
            ("admission", f"{target.consumer}-database-storage-pvc"),
        )
    denied(
        target,
        claim(support, ROUTINE_CLAIM_PREFIX + "size-control", "1Gi", storageClassName="standard"),
        reconciler,
        ("admission", f"{target.consumer}-database-storage-pvc"),
    )
    denied(
        target,
        claim(support, ROUTINE_CLAIM_PREFIX + "size-control", "1Gi", accessModes=["ReadWriteMany"]),
        reconciler,
        ("admission", f"{target.consumer}-database-storage-pvc"),
    )
    denied(
        target,
        claim(support, ROUTINE_CLAIM_PREFIX + "size-control", "1Gi", volumeName="foreign-retained"),
        reconciler,
        ("admission", f"{target.consumer}-demo-volume"),
    )
    for ns, count, size, reason in ((data, 4, "1Gi", "count"), (support, 2, "4Gi", "aggregate")):
        batch = []
        try:
            for index in range(count):
                batch.append(
                    create(
                        target,
                        claim(ns, f"{ROUTINE_CLAIM_PREFIX}{reason}-{index}", size),
                        reconciler,
                        dry_run=False,
                    )
                )
            denied(
                target,
                claim(ns, f"{ROUTINE_CLAIM_PREFIX}{reason}-extra", "1Gi"),
                reconciler,
                ("quota", "database-storage"),
            )
        finally:
            for item in batch:
                pvc_delete(target, item)
    return {"wholeGiB": "1–4", "maximumClaims": 4, "maximumRequestedGiB": 8}


def assert_job_marker_required(
    target: DelegationTarget, operation: Operation, actor: list[str]
) -> None:
    unmarked = operation.job()
    unmarked["metadata"].pop("labels")
    # Job defaulting copies PodTemplate labels onto an otherwise unlabeled Job.
    unmarked["spec"]["template"]["metadata"]["labels"].pop(ATTEMPT_LABEL)
    denied(
        target,
        unmarked,
        actor,
        ("admission", f"{target.consumer}-{operation.launcher}-job-marker"),
    )


def assert_unrelated_jobs(target: DelegationTarget, operation: Operation, foreign: str) -> None:
    # The foreign Job deliberately retains the marker so the immutable namespace
    # selector is tested independently from the object selector.
    unrelated = operation.job()
    unrelated["metadata"].update(name="delegation-unrelated-job", namespace=foreign)
    unrelated["spec"]["template"]["spec"]["serviceAccountName"] = "default"
    create(target, unrelated, [])
    unrelated["metadata"].update(namespace=operation.namespace)
    unrelated["metadata"].pop("labels")
    unrelated["spec"]["template"]["metadata"]["labels"].pop(ATTEMPT_LABEL)
    create(target, unrelated, [])


def routine_controller(target: DelegationTarget, workload: str, *, name: str) -> dict:
    namespace = namespaces(target)[0]
    labels = {ROUTINE_LABEL: "true", "app": name}
    template = {
        "metadata": {"labels": labels},
        "spec": {
            "serviceAccountName": ROUTINE_RUNTIME,
            "automountServiceAccountToken": False,
            "nodeSelector": worker_selector(target),
            "containers": [
                {
                    "name": "probe",
                    "image": "probe.invalid/control-only",
                    "resources": {
                        "requests": {"cpu": "50m", "memory": "64Mi"},
                        "limits": {"cpu": "100m", "memory": "128Mi"},
                    },
                }
            ],
        },
    }
    kind = "Deployment" if workload == "deployments" else "StatefulSet"
    controller = resource(
        kind,
        name,
        namespace,
        spec={
            "replicas": 1,
            "selector": {"matchLabels": labels},
            "template": template,
            **(
                {"strategy": {"type": "Recreate"}}
                if kind == "Deployment"
                else {"serviceName": name}
            ),
        },
    )
    controller["apiVersion"] = "apps/v1"
    controller["metadata"]["labels"] = labels
    return controller


def prove_routine_admission(target: DelegationTarget, reconciler: list[str]) -> None:
    for workload in ("deployments", "statefulsets"):
        controller = routine_controller(target, workload, name="delegation-routine-control")
        expected = ("admission", f"{target.consumer}-demo-routine-{workload}")
        create(target, controller, reconciler)
        altered = deepcopy(controller)
        altered["spec"]["replicas"] = 2
        denied(target, altered, reconciler, expected)
        altered = deepcopy(controller)
        altered["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"]["memory"] = (
            "513Mi"
        )
        denied(target, altered, reconciler, expected)
        ordinary = deepcopy(controller)
        ordinary["spec"]["template"]["spec"]["volumes"] = [
            {
                "name": "data",
                "persistentVolumeClaim": {"claimName": ROUTINE_CLAIM_PREFIX + "fixture"},
            }
        ]
        create(target, ordinary, reconciler)
        for field, replacement in (
            ("serviceAccountName", "credential-operator"),
            ("automountServiceAccountToken", True),
            ("imagePullSecrets", [{"name": "credential-operator"}]),
            ("volumes", [{"name": "credentials", "secret": {"secretName": "operator"}}]),
            (
                "volumes",
                [
                    {
                        "name": "credentials",
                        "projected": {"sources": [{"serviceAccountToken": {"path": "token"}}]},
                    }
                ],
            ),
            (
                "volumes",
                [{"name": "data", "persistentVolumeClaim": {"claimName": "operator-data"}}],
            ),
        ):
            altered = deepcopy(controller)
            altered["spec"]["template"]["spec"][field] = replacement
            denied(target, altered, reconciler, expected)
        for field, value in (
            (
                "env",
                [
                    {
                        "name": "KEY",
                        "valueFrom": {"secretKeyRef": {"name": "operator", "key": "key"}},
                    }
                ],
            ),
            ("envFrom", [{"secretRef": {"name": "operator"}}]),
        ):
            altered = deepcopy(controller)
            altered["spec"]["template"]["spec"]["containers"][0][field] = value
            denied(target, altered, reconciler, expected)


def prove_operator_authority(target: DelegationTarget, reconciler: list[str]) -> None:
    if isinstance(target, Target):
        # The capped qualification requires the preceding CNPG installation.
        database = cluster(target, namespaces(target)[1])
        create(target, database, [])
        denied(target, database, reconciler, ("authorization", "forbidden"))
    protected = routine_controller(target, "deployments", name="delegation-operator-control")
    protected["metadata"].pop("labels")
    protected["spec"]["replicas"] = 0
    protected["spec"]["template"]["spec"]["containers"][0]["envFrom"] = [
        {"secretRef": {"name": "operator-placeholder"}}
    ]
    created = create(target, protected, [], dry_run=False)
    try:
        for verb, extra in (
            (
                "patch",
                [
                    "--type=merge",
                    "-p",
                    json.dumps(
                        {
                            "metadata": {"labels": {ROUTINE_LABEL: "true"}},
                            "spec": {
                                "template": routine_controller(
                                    target, "deployments", name=created["metadata"]["name"]
                                )["spec"]["template"]
                            },
                        }
                    ),
                ],
            ),
            ("delete", []),
        ):
            try:
                kube(
                    target,
                    [
                        *reconciler,
                        "-n",
                        created["metadata"]["namespace"],
                        verb,
                        "deployment",
                        created["metadata"]["name"],
                        "--dry-run=server",
                        *extra,
                    ],
                )
            except CommandFailure as error:
                if error.denial != ("admission", f"{target.consumer}-demo-routine-deployments"):
                    raise ValueError(
                        "Native operator fixture rejection did not come from admission"
                    ) from None
            else:
                raise ValueError("Demo reconciler could change a credential-operator controller")
    finally:
        uid_delete(target, created)


def prove(target: DelegationTarget, operation: Operation, foreign: str) -> dict:
    ops = operations_namespace(target)
    actor = as_account(ops, operation.launcher)
    reconciler = as_account(ops, RECONCILER)
    pod = as_account(operation.namespace, operation.runtime)
    ns = operation.namespace
    for tested, verb, kind, scope, allowed in [
        (actor, "create", "jobs.batch", ns, True),
        (actor, "create", "jobs.batch", foreign, False),
        (actor, "patch", "jobs.batch", ns, False),
        (actor, "delete", "jobs.batch", ns, False),
        (actor, "create", "cronjobs.batch", ns, False),
        (actor, "create", "pods", ns, False),
        (actor, "create", "pods/exec", ns, False),
        (actor, "get", "pods/log", ns, False),
        (actor, "get", "secrets", ns, False),
        (actor, "create", "serviceaccounts/token", ops, False),
        (actor, "create", "persistentvolumeclaims", ns, False),
        (actor, "create", "rolebindings.rbac.authorization.k8s.io", ns, False),
        (actor, "create", "namespaces", None, False),
        (pod, "create", "jobs.batch", ns, False),
        (pod, "get", "secrets", ns, False),
        (reconciler, "create", "persistentvolumeclaims", namespaces(target)[2], True),
        (reconciler, "create", "configmaps", foreign, False),
        (reconciler, "create", "jobs.batch", ns, False),
        (reconciler, "create", "pods", ns, False),
        (reconciler, "get", "secrets", ns, False),
        (reconciler, "create", "secrets", ns, False),
        (reconciler, "patch", "secrets", ns, False),
        (reconciler, "get", "clusters.postgresql.cnpg.io", namespaces(target)[1], True),
        (reconciler, "create", "clusters.postgresql.cnpg.io", namespaces(target)[1], False),
        (reconciler, "patch", "clusters.postgresql.cnpg.io", namespaces(target)[1], False),
        (as_account(namespaces(target)[0], ROUTINE_RUNTIME), "get", "secrets", ns, False),
        (reconciler, "create", "serviceaccounts/token", ops, False),
        (reconciler, "update", "podtemplates", ns, False),
        (reconciler, "delete", "persistentvolumeclaims", ns, False),
        (reconciler, "create", "clusterroles.rbac.authorization.k8s.io", None, False),
    ]:
        decision(target, tested, verb, kind, scope, yes=allowed)
    expected = ("admission", f"{target.consumer}-{operation.launcher}-job")
    # The positive is the exact same principal, namespace and API entry point
    # as the altered attempts. Any compile/defaulting mismatch fails the gate.
    create(target, operation.job(), actor)
    assert_unrelated_jobs(target, operation, foreign)
    assert_job_marker_required(target, operation, actor)
    prove_routine_admission(target, reconciler)
    prove_operator_authority(target, reconciler)
    for field, replacement in {
        "serviceAccountName": "default",
        "automountServiceAccountToken": True,
        "nodeSelector": {"kubernetes.io/hostname": target.name + "-control-plane"},
        "volumes": [{"name": "other", "secret": {"secretName": "foreign-secret"}}],
    }.items():
        altered = operation.job()
        altered["spec"]["template"]["spec"][field] = replacement
        denied(target, altered, actor, expected)
    for volume_source in (
        {"hostPath": {"path": "/var"}},
        {"persistentVolumeClaim": {"claimName": "foreign-claim"}},
        {"projected": {"sources": [{"serviceAccountToken": {"path": "token"}}]}},
    ):
        altered = operation.job()
        altered["spec"]["template"]["spec"]["volumes"] = [{"name": "other", **volume_source}]
        denied(target, altered, actor, expected)
    altered = operation.job()
    altered["spec"]["template"]["spec"]["containers"][0]["args"] = ["unreviewed-command"]
    denied(target, altered, actor, expected)
    altered = operation.job()
    altered["spec"]["template"]["spec"]["containers"][0]["env"].reverse()
    denied(target, altered, actor, expected)
    altered = operation.job()
    altered["metadata"]["name"] = "different-attempt"
    denied(target, altered, actor, expected)
    altered = operation.job()
    altered["spec"]["parallelism"] = 2
    denied(target, altered, actor, expected)
    placement = resource("Pod", "delegation-placement-control", ns, spec=deepcopy(operation.pod))
    placement["spec"]["volumes"] = [
        {"name": "data", "persistentVolumeClaim": {"claimName": "delegation-placement-control"}}
    ]
    create(target, placement, [])
    unpinned = deepcopy(placement)
    unpinned["spec"].pop("nodeSelector")
    denied(target, unpinned, [], ("admission", f"{target.consumer}-demo-placement"))
    service = resource(
        "Service",
        "delegation-private",
        ns,
        spec={
            "type": "ClusterIP",
            "ports": [{"port": 443}],
            "selector": {"probe": "isolated"},
        },
    )
    service["metadata"]["labels"] = {ROUTINE_LABEL: "true"}
    create(target, service, reconciler)
    exposed = deepcopy(service)
    exposed["spec"]["type"] = "NodePort"
    denied(target, exposed, reconciler, ("admission", f"{target.consumer}-demo-service"))
    denied(
        target,
        resource("ConfigMap", "unrelated", foreign, data={"marker": "unchanged"}),
        reconciler,
        ("authorization", "forbidden"),
    )
    token = resource(
        "Secret",
        "delegation-token-control",
        ns,
        type="kubernetes.io/service-account-token",
    )
    token["metadata"]["annotations"] = {"kubernetes.io/service-account.name": operation.runtime}
    denied(target, token, reconciler, ("authorization", "forbidden"))
    denied(target, token, [], ("admission", f"{target.consumer}-demo-secret"))
    return {
        "jobAdmission": "approved, altered and unrelated attempts exercised",
        "routineControllerAdmission": "ordinary work admitted and credential references refused",
        "storageQuota": prove_storage(target, reconciler),
    }


def observer_actor(operation: Operation) -> list[str]:
    subject = operation.observer
    if not subject or subject["kind"] != "ServiceAccount":
        raise ValueError("Neutral Job qualification requires its provider observer ServiceAccount")
    return as_account(subject["namespace"], subject["name"])


def get_jobs_raw(
    target: DelegationTarget,
    actor: list[str],
    namespace: str,
    *,
    name: str | None = None,
    selector: str | None = None,
    watch: bool = False,
    version: str | None = None,
) -> str:
    path = f"/apis/batch/v1/namespaces/{namespace}/jobs"
    if name is not None:
        path += f"/{name}"
    query = {}
    if selector is not None:
        query["fieldSelector"] = f"metadata.name={selector}"
    if watch:
        query.update(watch="true", timeoutSeconds="5")
    if version is not None:
        query["resourceVersion"] = version
    if query:
        path += "?" + urlencode(query)
    return kube(target, [*actor, "get", "--raw", path], request_timeout=15)


def require_forbidden_job_read(
    target: DelegationTarget,
    actor: list[str],
    namespace: str,
    *,
    name: str | None = None,
    selector: str | None = None,
    watch: bool = False,
) -> None:
    try:
        get_jobs_raw(target, actor, namespace, name=name, selector=selector, watch=watch)
    except CommandFailure as error:
        if error.timed_out or error.denial != ("authorization", "forbidden"):
            raise
        verb = "watch" if watch else "get" if name is not None else "list"
        # Kubernetes assigns the exact metadata.name selector to the
        # authorization name on collection list and watch requests.
        decision(target, actor, verb, "jobs.batch", namespace, name=name or selector, yes=False)
    else:
        raise ValueError("Native Job request escaped the observer's reviewed authorization")


def prove_observer_scope(target: DelegationTarget, operation: Operation, foreign: str) -> None:
    actor, ns = observer_actor(operation), operation.namespace
    wrong = "other-delegation-job"
    require_forbidden_job_read(target, actor, ns, name=wrong)
    require_forbidden_job_read(target, actor, foreign, name=operation.name)
    for watch in (False, True):
        require_forbidden_job_read(target, actor, ns, watch=watch)
        require_forbidden_job_read(target, actor, ns, selector=wrong, watch=watch)
        require_forbidden_job_read(target, actor, foreign, selector=operation.name, watch=watch)
    denied(target, operation.job(), actor, ("authorization", "forbidden"))
    decision(target, actor, "deletecollection", "jobs.batch", ns, yes=False)
    for verb, resource_kind in (
        ("update", "jobs.batch"),
        ("patch", "jobs.batch"),
        ("delete", "jobs.batch"),
        ("update", "jobs/status.batch"),
        ("patch", "jobs/status.batch"),
    ):
        decision(target, actor, verb, resource_kind, ns, name=operation.name, yes=False)


def prove_observer_revoked(target: DelegationTarget, operation: Operation) -> None:
    actor, ns, name = observer_actor(operation), operation.namespace, operation.name
    with runtime.deadline(20):
        while allowed(target, actor, "get", "jobs.batch", ns, name=name):
            time.sleep(1)
    require_forbidden_job_read(target, actor, ns, name=name)
    require_forbidden_job_read(target, actor, ns, selector=name)
    require_forbidden_job_read(target, actor, ns, selector=name, watch=True)


def observer_job_uid(job: dict, operation: Operation) -> str:
    meta = job.get("metadata", {})
    uid = meta.get("uid")
    if (
        job.get("kind") != "Job"
        or job.get("apiVersion") != "batch/v1"
        or (meta.get("namespace"), meta.get("name")) != (operation.namespace, operation.name)
        or meta.get("labels", {}).get(ATTEMPT_LABEL) != operation.launcher
        or not isinstance(uid, str)
        or not uid
    ):
        raise ValueError("Deployment observer did not receive the exact reviewed Job identity")
    return uid


def _empty_job_version(target: DelegationTarget, operation: Operation, actor: list[str]) -> str:
    baseline = json.loads(get_jobs_raw(target, actor, operation.namespace, selector=operation.name))
    version = baseline.get("metadata", {}).get("resourceVersion")
    if (
        baseline.get("kind") != "JobList"
        or baseline.get("items") != []
        or not isinstance(version, str)
        or version in {"", "0"}
    ):
        raise ValueError("Deployment observer could not establish an unused Job-name baseline")
    return version


def run_job(target: DelegationTarget, operation: Operation) -> dict:
    ns = operation.namespace
    actor = as_account(operations_namespace(target), operation.launcher)
    observer = observer_actor(operation)
    version = _empty_job_version(target, operation, observer)
    watching = Event()
    watch_context = copy_context()

    def watch_job() -> str:
        watching.set()
        return watch_context.run(
            get_jobs_raw, target, observer, ns, selector=operation.name, watch=True, version=version
        )

    # Schedule the observer's request before the POST. The explicit list
    # version preserves the addition if the API serves the POST first.
    with ThreadPoolExecutor(max_workers=1) as executor:
        watch = executor.submit(watch_job)
        if not watching.wait(runtime.remaining_timeout(5)):
            raise ValueError("Could not start the deployment observer's Job watch")
        if watch.done():
            watch.result()
            raise ValueError("Deployment observer's Job watch ended before submission")
        kube(target, [*actor, "create", "-f", "-", "-o", "name"], [operation.job()])
        stream = watch.result()
    uid = _replayed_job_uid(stream, operation)
    observed = json.loads(get_jobs_raw(target, observer, ns, name=operation.name))
    if observer_job_uid(observed, operation) != uid:
        raise ValueError("Deployment observer's watch and Job read returned different identities")
    return {
        **_completed_job(target, operation, target, actor, uid),
        "observer": {"baselineResourceVersion": version, "firstWatchEvent": "ADDED"},
    }


def _replayed_job_uid(stream: str, operation: Operation) -> str:
    events = [json.loads(line) for line in stream.splitlines() if line.strip()]
    if not events or events[0]["type"] != "ADDED":
        raise ValueError("Deployment observer missed the original Job addition")
    uid = observer_job_uid(events[0]["object"], operation)
    for event in events[1:]:
        if event["type"] != "MODIFIED" or observer_job_uid(event["object"], operation) != uid:
            raise ValueError("Deployment observer saw a different Job or an incomplete watch")
    return uid


def _completed_job(
    target: DelegationTarget,
    operation: Operation,
    launcher: DelegationTarget,
    actor: list[str],
    uid: str,
) -> dict:
    ns = operation.namespace
    kube(
        target,
        ["-n", ns, "wait", "--for=condition=Complete", f"job/{operation.name}", "--timeout=100s"],
        request_timeout=100,
    )
    direct = json.loads(
        kube(launcher, [*actor, "-n", ns, "get", "job", operation.name, "-o", "json"])
    )
    items = json.loads(
        kube(
            target,
            [
                "-n",
                ns,
                "get",
                "pods",
                "-l",
                f"batch.kubernetes.io/controller-uid={uid}",
                "-o",
                "json",
            ],
        )
    )["items"]
    if (
        len(items) != 1
        or owner_uid(items[0]) != uid
        or direct["metadata"]["uid"] != uid
        or direct["status"].get("succeeded") != 1
        or direct["status"].get("failed", 0) != 0
    ):
        raise ValueError("Reviewed Job did not complete once with its exact owner")
    pod = items[0]
    spec, status = pod["spec"], pod["status"]
    wanted = operation.pod["containers"][0]
    if (
        spec.get("nodeName") != target.name + "-worker"
        or spec.get("serviceAccountName") != operation.runtime
        or spec.get("automountServiceAccountToken") is not False
        or spec.get("volumes")
        or spec.get("initContainers")
        or spec.get("ephemeralContainers")
        or len(spec["containers"]) != 1
        or any(
            spec["containers"][0].get(key) != wanted[key]
            for key in ("name", "image", "imagePullPolicy", "command", "resources")
        )
        or status.get("phase") != "Succeeded"
        or len(status.get("containerStatuses", [])) != 1
        or status["containerStatuses"][0].get("restartCount") != 0
        or status["containerStatuses"][0]["state"]["terminated"]["exitCode"] != 0
    ):
        raise ValueError("Qualified Job Pod differs from the exact bounded operation")
    return {
        "jobUID": uid,
        "podUID": pod["metadata"]["uid"],
        "node": spec["nodeName"],
        "exitCode": 0,
    }


def _token_client(
    target: RegisteredKindTarget, namespace: str, account: str, private_config: Path
) -> RegisteredKindTarget:
    """Issue a rehearsal-only credential with no provider identity in its config."""
    cluster = kube(
        target,
        [
            "config",
            "view",
            "--minify",
            "--flatten",
            "--raw",
            "-o",
            'jsonpath={.clusters[0].cluster.server}{"\\n"}{.clusters[0].cluster.certificate-authority-data}',
        ],
    ).splitlines()
    if len(cluster) != 2 or not cluster[0].startswith("https://") or not cluster[1]:
        raise ValueError("The registered cluster needs a verified HTTPS endpoint and CA")
    token = kube(target, ["-n", namespace, "create", "token", account, "--duration=15m"]).strip()
    if not token or any(char.isspace() for char in token):
        raise ValueError("Neutral ServiceAccount TokenRequest did not return a credential")
    config = {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": [
            {
                "name": target.name,
                "cluster": {"server": cluster[0], "certificate-authority-data": cluster[1]},
            }
        ],
        "contexts": [
            {"name": target.context, "context": {"cluster": target.name, "user": account}}
        ],
        "current-context": target.context,
        "users": [{"name": account, "user": {"token": token}}],
    }
    with open(private_config, "x", encoding="utf-8", opener=_private_file) as stream:
        json.dump(config, stream)
    client = replace(target, kubeconfig=private_config)
    _authenticate(client, username(namespace, account))
    return client


def _private_file(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def _authenticate(target: RegisteredKindTarget, expected: str) -> None:
    result = json.loads(kube(target, ["auth", "whoami", "-o", "json"]))
    if result["status"]["userInfo"]["username"] != expected:
        raise ValueError("Neutral credential authenticated as a different reviewed actor")


def _deny_impersonation(client: RegisteredKindTarget, namespace: str, account: str) -> None:
    review = {
        "apiVersion": "authorization.k8s.io/v1",
        "kind": "SelfSubjectAccessReview",
        "spec": {
            "resourceAttributes": {
                "verb": "impersonate",
                "group": "",
                "resource": "serviceaccounts",
                "namespace": namespace,
                "name": account,
            }
        },
    }
    status = create(client, review, [], dry_run=False)["status"]
    if status.get("evaluationError"):
        raise ValueError("Native demo SelfSubjectAccessReview had an evaluation error")
    if status.get("allowed") is not False:
        raise ValueError("A rehearsal credential can impersonate the other actor")


def _disconnect_readiness(channel: socket.socket | None) -> None:
    if channel is not None:
        with suppress(OSError):
            channel.shutdown(socket.SHUT_RDWR)


def _watch_events(descriptor: int, deadline: float, stopped: Event) -> Iterator[dict]:
    limit = 32768
    buffer = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(descriptor, selectors.EVENT_READ)
        while not stopped.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("The scoped Job watch exceeded its deadline")
            if not selector.select(min(0.1, remaining)):
                continue
            chunk = os.read(descriptor, limit + 1 - len(buffer))
            if not chunk:
                raise ValueError("The scoped Job watch disconnected")
            buffer.extend(chunk)
            while b"\n" in buffer:
                raw, _, buffer = buffer.partition(b"\n")
                try:
                    event = json.loads(raw)
                except ValueError:
                    raise ValueError("The scoped Job watch returned a malformed event") from None
                if not isinstance(event, dict) or event.get("type") not in (
                    "BOOKMARK",
                    "ADDED",
                    "MODIFIED",
                    "DELETED",
                ):
                    raise ValueError("The scoped Job watch returned an unexpected event")
                yield event
            if len(buffer) > limit:
                raise ValueError("The scoped Job watch event exceeded its size limit")


@contextmanager
def _initial_watch(
    observer: RegisteredKindTarget,
    operation: Operation,
    version: str,
    *,
    readiness: socket.socket | None = None,
) -> Iterator[tuple[Callable[[], None], dict]]:
    query = urlencode(
        {
            "fieldSelector": f"metadata.name={operation.name}",
            "watch": "true",
            "allowWatchBookmarks": "true",
            "sendInitialEvents": "true",
            "resourceVersionMatch": "NotOlderThan",
            "resourceVersion": version,
            "timeoutSeconds": "90",
        }
    )
    path = f"/apis/batch/v1/namespaces/{operation.namespace}/jobs?{query}"
    timeout = runtime.remaining_timeout(92)
    deadline = time.monotonic() + timeout
    command = [
        "kubectl",
        "--kubeconfig",
        str(observer.path("kubeconfig")),
        "--context",
        observer.context,
        f"--request-timeout={timeout}s",
        "get",
        "--raw",
        path,
    ]
    initialized: Future[dict] = Future()
    disconnected: Future[None] = Future()
    stopped = Event()
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )

    def monitor() -> None:
        try:
            assert process.stdout is not None
            for event in _watch_events(process.stdout.fileno(), deadline, stopped):
                if initialized.done():
                    continue
                metadata = event.get("object", {}).get("metadata", {})
                if (
                    event["type"] != "BOOKMARK"
                    or metadata.get("annotations", {}).get("k8s.io/initial-events-end") != "true"
                    or not metadata.get("resourceVersion")
                ):
                    raise ValueError("The scoped watch did not initialize with an empty snapshot")
                initialized.set_result(event)
        except Exception as error:
            disconnected.set_exception(error)
            _disconnect_readiness(readiness)
            if not initialized.done():
                initialized.set_exception(error)

    def require_live() -> None:
        if disconnected.done():
            disconnected.result()
        if process.poll() is not None:
            _disconnect_readiness(readiness)
            raise ValueError("The scoped Job watch disconnected")

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(monitor)
            try:
                bookmark = initialized.result(timeout=runtime.remaining_timeout(20))
                require_live()
                yield require_live, bookmark
            except (Exception, KeyboardInterrupt):
                _disconnect_readiness(readiness)
                raise
            finally:
                stopped.set()
    finally:
        terminate(process)


@contextmanager
def _preparing(
    target: RegisteredKindTarget,
    operation: Operation,
    configure: Callable[..., dict],
    *,
    after_binding_create: Callable[[], None] | None = None,
) -> Iterator[tuple[socket.socket, Future[dict], dict]]:
    provider, observer = socket.socketpair()

    def prepare() -> dict:
        with provider:
            return configure(
                target,
                operation,
                target.kube_system_uid,
                readiness_fd=provider.fileno(),
                after_binding_create=after_binding_create,
            )

    context = copy_context()

    def run() -> dict:
        return context.run(prepare)

    with ThreadPoolExecutor(max_workers=1) as executor, observer:
        pending = executor.submit(run)
        try:
            observer.settimeout(runtime.remaining_timeout(85))
            try:
                with observer.makefile("rb") as stream:
                    raw = stream.readline(32769)
            except OSError:
                if pending.done():
                    pending.result()
                raise
            if not raw:
                # The endpoint closes just before the worker records its outcome.
                pending.result(timeout=5)
            if not raw.endswith(b"\n") or len(raw) > 32768:
                if pending.done():
                    pending.result()
                raise ValueError("The provider did not send a bounded readiness challenge")
            challenge = json.loads(raw)
            yield observer, pending, challenge
        finally:
            _disconnect_readiness(observer)


def _gate_record(target: RegisteredKindTarget, operation: Operation) -> dict:
    file = target.directory / f"{target.name}.delegation-configure-{operation.launcher}.json"
    receipt = json.loads(read_bounded(file))
    if (
        receipt["incarnation"] != target.kube_system_uid
        or receipt["operationDigest"] != operation.digest
    ):
        raise ValueError("Configure evidence differs from the reviewed neutral attempt")
    return receipt["launchGate"]


def _await_expiry(cutoff: datetime) -> None:
    remaining = (cutoff - datetime.now(UTC)).total_seconds()
    if remaining > runtime.remaining_timeout(125):
        raise ValueError("Insufficient rehearsal time to exercise native cutoff")
    if remaining > 0:
        time.sleep(remaining)


def _same_job_after_disconnect(
    observer: RegisteredKindTarget, operation: Operation, version: str
) -> str:
    watch = get_jobs_raw(
        observer, [], operation.namespace, selector=operation.name, watch=True, version=version
    )
    uid = _replayed_job_uid(watch, operation)
    observed = json.loads(get_jobs_raw(observer, [], operation.namespace, name=operation.name))
    if observer_job_uid(observed, operation) != uid:
        raise ValueError("Read-only replay did not recover the original Job")
    return uid


def _withdrawal_reads(
    target: RegisteredKindTarget,
    operation: Operation,
    launcher: RegisteredKindTarget,
    observer: RegisteredKindTarget,
) -> None:
    subject = operation.observer
    if subject is None:
        raise ValueError("Gated qualification requires a scoped observer")
    _authenticate(launcher, username(operations_namespace(target), operation.launcher))
    _authenticate(observer, username(subject["namespace"], subject["name"]))
    denied(launcher, operation.job(), [], ("authorization", "forbidden"))
    for name, selector, watch in (
        (operation.name, None, False),
        (None, operation.name, False),
        (None, operation.name, True),
    ):
        try:
            get_jobs_raw(
                observer, [], operation.namespace, name=name, selector=selector, watch=watch
            )
        except CommandFailure as error:
            if error.timed_out or error.denial != ("authorization", "forbidden"):
                raise
        else:
            raise ValueError("A still-authenticating observer retained Job read access")


def _exercise_admitted_launch(
    target: RegisteredKindTarget,
    operation: Operation,
    observer: RegisteredKindTarget,
    directory: Path,
    configure: Callable[..., dict],
    withdraw: Callable[..., dict],
) -> dict:
    ops = operations_namespace(target)
    subject = operation.observer
    if subject is None:
        raise ValueError("Gated qualification needs a reviewed neutral observer")
    with _preparing(target, operation, configure) as (channel, pending, challenge):
        launcher = _token_client(target, ops, operation.launcher, directory / operation.name)
        _deny_impersonation(launcher, subject["namespace"], subject["name"])
        _deny_impersonation(observer, ops, operation.launcher)
        denied(launcher, operation.job(), [], ("authorization", "forbidden"))
        version = _empty_job_version(observer, operation, [])
        with _initial_watch(observer, operation, version, readiness=channel) as (
            require_live,
            bookmark,
        ):
            channel.sendall(_watch_acknowledgment(challenge, version, bookmark))
            handoff = pending.result(timeout=runtime.remaining_timeout(80))["launchGate"]
            require_live()
            if not handoff["handoffReady"]:
                raise ValueError("Launcher handoff arrived without a verified live watch")
            if (
                handoff["emptyListResourceVersion"] != version
                or handoff["initialBookmarkResourceVersion"]
                != bookmark["object"]["metadata"]["resourceVersion"]
            ):
                raise ValueError("Handoff did not retain both watch resource versions")
            delivered = datetime.now(UTC)
            job = create(launcher, operation.job(), [], dry_run=False)
    disconnected = datetime.now(UTC)
    cutoff = datetime.fromisoformat(handoff["cutoff"])
    original_uid = observer_job_uid(job, operation)
    if disconnected >= cutoff:
        raise ValueError("Observer did not disconnect inside the original launch window")
    if _same_job_after_disconnect(observer, operation, version) != original_uid:
        raise ValueError("Original Job UID differs from the acknowledgment-independent replay")
    completed = _completed_job(target, operation, launcher, [], original_uid)
    _await_expiry(cutoff)
    decision(
        target,
        as_account(ops, operation.launcher),
        "create",
        "jobs.batch",
        operation.namespace,
        yes=True,
    )
    marker = f"{target.consumer}-{operation.launcher}-job-marker"
    denied(launcher, operation.job(), [], ("admission", marker), dry_run=False)
    if _same_job_after_disconnect(observer, operation, version) != original_uid:
        raise ValueError("Observer could not recover the original Job after the cutoff")
    withdrawn = withdraw(target, operation, target.kube_system_uid)
    if withdrawn["jobUID"] != original_uid:
        raise ValueError("Withdrawal did not account for the original Job")
    _withdrawal_reads(target, operation, launcher, observer)
    record = _gate_record(target, operation)
    origin = datetime.fromisoformat(record["observerBinding"]["creationTimestamp"])
    accepted = datetime.fromisoformat(job["metadata"]["creationTimestamp"])
    if not origin <= accepted < cutoff or (cutoff - origin).total_seconds() != 120:
        raise ValueError("Neutral Job was not stamped inside the reviewed 120-second window")
    return {
        **completed,
        "cutoff": handoff["cutoff"],
        "emptyListResourceVersion": version,
        "initialBookmarkResourceVersion": handoff["initialBookmarkResourceVersion"],
        "readinessElapsedSeconds": (
            datetime.fromisoformat(record["readinessVerifiedAt"]) - origin
        ).total_seconds(),
        "activationElapsedSeconds": (
            datetime.fromisoformat(record["activation"]["verifiedAt"]) - origin
        ).total_seconds(),
        "secondsLeftAtHandoff": (cutoff - delivered).total_seconds(),
        "secondsLeftAtCreate": (cutoff - accepted).total_seconds(),
        "preReadinessCreateDenied": True,
        "directActorImpersonationDenied": True,
        "sameJobRecoveredAfterDisconnectAndCutoff": True,
        "postCutoffCreateDeniedByAdmission": True,
        "withdrawalDeniedBothAuthenticatedActors": True,
    }


def _require_rejected_preparation(pending: Future[dict]) -> None:
    try:
        pending.result(timeout=runtime.remaining_timeout(20))
    except failure.Failure:
        return
    raise ValueError("Gated configure unexpectedly released the launcher handoff")


def _watch_acknowledgment(challenge: dict, version: str, bookmark: dict) -> bytes:
    return (
        json.dumps(
            {**challenge, "emptyListResourceVersion": version, "initialBookmark": bookmark}
        ).encode()
        + b"\n"
    )


def _prove_stale_readiness(
    target: RegisteredKindTarget,
    operation: Operation,
    observer: RegisteredKindTarget,
    configure: Callable[..., dict],
) -> str:
    with _preparing(target, operation, configure) as (channel, pending, challenge):
        version = _empty_job_version(observer, operation, [])
        with _initial_watch(observer, operation, version, readiness=channel) as (_, bookmark):
            stale = _watch_acknowledgment(challenge, version, bookmark)
    _require_rejected_preparation(pending)
    first = _gate_record(target, operation)
    with _preparing(target, operation, configure) as (channel, pending, _):
        channel.sendall(stale)
        _require_rejected_preparation(pending)
    final = _gate_record(target, operation)
    if final["cutoff"] != first["cutoff"] or final.get("activationIntent"):
        raise ValueError("A saved acknowledgment unexpectedly armed a new preparation")
    return first["cutoff"]


def _exercise_interrupted_activation(
    target: RegisteredKindTarget,
    operation: Operation,
    observer: RegisteredKindTarget,
    directory: Path,
    configure: Callable[..., dict],
    withdraw: Callable[..., dict],
) -> dict:
    original_cutoff = _prove_stale_readiness(target, operation, observer, configure)
    created = Event()

    def interrupt() -> None:
        created.set()
        raise KeyboardInterrupt

    with _preparing(target, operation, configure, after_binding_create=interrupt) as (
        channel,
        pending,
        challenge,
    ):
        launcher = _token_client(
            target, operations_namespace(target), operation.launcher, directory / operation.name
        )
        version = _empty_job_version(observer, operation, [])
        with _initial_watch(observer, operation, version, readiness=channel) as (_, bookmark):
            channel.sendall(_watch_acknowledgment(challenge, version, bookmark))
            _require_rejected_preparation(pending)
    first = _gate_record(target, operation)
    if not created.is_set() or not first.get("activationIntent") or first.get("activation"):
        raise ValueError(
            "The activation interruption did not leave the intended durable checkpoint"
        )
    binding = json.loads(
        kube(
            target,
            ["-n", operation.namespace, "get", "rolebinding", operation.launcher, "-o", "json"],
        )
    )["metadata"]
    recovered = configure(target, operation, target.kube_system_uid)["launchGate"]
    if (
        recovered["handoffReady"]
        or recovered["cutoff"] != first["cutoff"]
        or recovered["cutoff"] != original_cutoff
        or recovered["launcherBinding"]["uid"] != binding["uid"]
    ):
        raise ValueError("Reentry failed to reconcile the original binding without launch")
    try:
        withdraw(target, operation, target.kube_system_uid)
    except UnresolvedSubmission:
        pass
    else:
        raise ValueError("Interrupted qualification unexpectedly withdrew observation")
    _empty_job_version(observer, operation, [])
    denied(launcher, operation.job(), [], ("authorization", "forbidden"))
    closure = {}
    if target.delegation_audit_policy:
        _await_expiry(datetime.fromisoformat(first["cutoff"]))
        closure = _qualify_empty_withdrawal(
            target, operation, launcher, observer, withdraw, interrupt_disposition=True
        )
    return {
        **closure,
        "cutoff": first["cutoff"],
        "bindingUID": binding["uid"],
        "readOnlyRecovery": True,
        "staleReadinessRejected": True,
        "unresolvedSubmissionRetainsObservation": True,
    }


def _exercise_delayed_readiness(
    target: RegisteredKindTarget,
    operation: Operation,
    observer: RegisteredKindTarget,
    directory: Path,
    configure: Callable[..., dict],
    withdraw: Callable[..., dict],
) -> dict:
    with _preparing(target, operation, configure) as (_, pending, _):
        launcher = _token_client(
            target, operations_namespace(target), operation.launcher, directory / operation.name
        )
        first = _gate_record(target, operation)
        cutoff = datetime.fromisoformat(first["cutoff"])
        _await_expiry(cutoff)
        _require_rejected_preparation(pending)
    # The scoped observer can initialize after the CREATE window expired.
    # This can never be used to mint a new cutoff or reopen admission.
    with _initial_watch(observer, operation, _empty_job_version(observer, operation, [])):
        try:
            configure(target, operation, target.kube_system_uid)
        except (ValueError, failure.Failure):
            pass
        else:
            raise ValueError("The expired neutral attempt was accepted on reentry")
    final = _gate_record(target, operation)
    if final["cutoff"] != first["cutoff"] or final.get("activationIntent"):
        raise ValueError("Delayed initialization unexpectedly changed or armed the launch window")
    denied(launcher, operation.job(), [], ("authorization", "forbidden"))
    if withdraw(target, operation, target.kube_system_uid)["jobUID"] is not None:
        raise ValueError("An expired launch attempt unexpectedly created a Job")
    _withdrawal_reads(target, operation, launcher, observer)
    return {"cutoff": final["cutoff"], "expiredBeforeReadiness": True}


class _WithdrawalInterrupted(Exception):
    """Interrupt the neutral rehearsal after the durable disposition."""


def _qualify_empty_withdrawal(
    target: RegisteredKindTarget,
    operation: Operation,
    launcher: RegisteredKindTarget,
    observer: RegisteredKindTarget,
    withdraw: Callable[..., dict],
    *,
    interrupt_disposition: bool = False,
) -> dict:
    from .withdrawal_audit import closure_interval

    interrupted_proof = None
    if interrupt_disposition:

        def interrupt(disposition: dict) -> None:
            nonlocal interrupted_proof
            interrupted_proof = closure_interval(disposition)
            raise _WithdrawalInterrupted

        try:
            withdraw(target, operation, target.kube_system_uid, after_disposition=interrupt)
        except _WithdrawalInterrupted:
            if interrupted_proof is None:
                raise ValueError(
                    "Interrupted withdrawal did not record its closure proof"
                ) from None
        else:
            raise ValueError("Neutral withdrawal missed the durable interruption checkpoint")
        _empty_job_version(observer, operation, [])

    receipt = withdraw(target, operation, target.kube_system_uid)
    interval = closure_interval(receipt)
    if (
        interval is None
        or (interrupted_proof is not None and interval != interrupted_proof)
        or receipt["outcome"] != "withdrawn"
        or withdraw(target, operation, target.kube_system_uid) != receipt
    ):
        raise ValueError("Neutral empty Job window did not close idempotently")
    _withdrawal_reads(target, operation, launcher, observer)
    return {
        "closureProofDigest": interval["proofDigest"],
        "reservedUnmarkedJobDenied": True,
        **({"interruptedWithdrawalResumed": True} if interrupt_disposition else {}),
    }


@contextmanager
def _hold_job_body(
    launcher: RegisteredKindTarget,
    operation: Operation,
    nonce: str,
) -> Iterator[Callable[[], None]]:
    # This file was created solely for the neutral launcher's TokenRequest.
    config = json.loads(read_bounded(launcher.path("kubeconfig")))
    [cluster] = config["clusters"]
    [user] = config["users"]
    server = urlsplit(cluster["cluster"]["server"])
    if server.scheme != "https" or server.hostname != "127.0.0.1" or server.path:
        raise ValueError("Neutral partial request requires the registered loopback API")
    context = ssl.create_default_context(
        cadata=base64.b64decode(cluster["cluster"]["certificate-authority-data"]).decode("ascii")
    )
    client = http.client.HTTPSConnection(
        server.hostname, server.port, context=context, timeout=runtime.remaining_timeout(20)
    )
    path = f"/apis/batch/v1/namespaces/{operation.namespace}/jobs?" + urlencode(
        {"fieldManager": nonce, "timeout": "45s"}
    )
    body = json.dumps(operation.job()).encode()
    try:
        client.putrequest("POST", path)
        client.putheader("Authorization", "Bearer " + user["user"]["token"])
        client.putheader("Content-Type", "application/json")
        client.putheader("Content-Length", str(len(body)))
        client.endheaders(body[:-1])

        def submit_tail() -> None:
            client.send(body[-1:])
            response = client.getresponse()
            status = json.loads(response.read(16384))
            marker = f"{launcher.consumer}-{operation.launcher}-job-marker"
            expected = f"ValidatingAdmissionPolicy '{marker}' with binding '{marker}' denied request: {CUTOFF_DENIAL}"
            if (
                response.status != 422
                or status.get("reason") != "Invalid"
                or not any(
                    cause.get("message") == expected
                    for cause in status.get("details", {}).get("causes", [])
                )
            ):
                raise ValueError("Neutral in-flight Job did not reach the native cutoff denial")

        yield submit_tail
    finally:
        client.close()


def _qualify_expired_job(
    target: RegisteredKindTarget,
    operation: Operation,
    observer: RegisteredKindTarget,
    directory: Path,
    configure: Callable[..., dict],
    withdraw: Callable[..., dict],
    *,
    hold_body: bool,
) -> dict:
    with _preparing(target, operation, configure) as (channel, pending, challenge):
        launcher = _token_client(
            target, operations_namespace(target), operation.launcher, directory / operation.name
        )
        version = _empty_job_version(observer, operation, [])
        with _initial_watch(observer, operation, version, readiness=channel) as (
            require_live,
            bookmark,
        ):
            channel.sendall(_watch_acknowledgment(challenge, version, bookmark))
            handoff = pending.result(timeout=runtime.remaining_timeout(60))["launchGate"]
            require_live()
    cutoff = datetime.fromisoformat(handoff["cutoff"])

    if hold_body:
        # Keep a legitimate authenticated POST inside the server across
        # cutoff and withdrawal without changing the admission chain.
        if (remaining := (cutoff - datetime.now(UTC)).total_seconds()) > 4:
            time.sleep(remaining - 4)
        nonce = "delegation-pending-" + secrets.token_hex(16)
        with _hold_job_body(launcher, operation, nonce) as complete:
            _await_expiry(cutoff)
            try:
                withdraw(target, operation, target.kube_system_uid)
            except UnresolvedSubmission:
                pass
            else:
                raise ValueError("Withdrawal released observation for a pending native CREATE")
            _empty_job_version(observer, operation, [])
            from .withdrawal_audit import pending_before_cutoff

            if not pending_before_cutoff(target, operation, nonce):
                raise ValueError("Native audit did not record the CREATE in flight across cutoff")
            complete()
    else:
        _await_expiry(cutoff)
        marker = f"{target.consumer}-{operation.launcher}-job-marker"
        denied(launcher, operation.job(), [], ("admission", marker), dry_run=False)
    return _qualify_empty_withdrawal(target, operation, launcher, observer, withdraw)


def prove_launch_gate(
    target: RegisteredKindTarget,
    operation: Operation,
    other_attempts: tuple[Operation, Operation],
    configure: Callable[..., dict],
    withdraw: Callable[..., dict],
    *,
    audit_attempts: tuple[Operation, Operation] | None = None,
) -> dict:
    """Qualify the optional gate with native watches and direct scoped credentials."""
    subject = operation.observer
    if subject is None or subject["kind"] != "ServiceAccount":
        raise ValueError("Gated qualification needs a reviewed neutral observer ServiceAccount")
    with TemporaryDirectory(
        prefix="launch-gate-credentials-", dir=target.path("kubeconfig").parent
    ) as tmp:
        directory = Path(tmp)
        observer = _token_client(
            target, subject["namespace"], subject["name"], directory / "observer"
        )
        cases = {
            "normal": _exercise_admitted_launch(
                target, operation, observer, directory, configure, withdraw
            ),
            "delayedReadiness": _exercise_delayed_readiness(
                target, other_attempts[1], observer, directory, configure, withdraw
            ),
            "interruption": _exercise_interrupted_activation(
                target, other_attempts[0], observer, directory, configure, withdraw
            ),
        }
        if audit_attempts:
            for name, attempt, hold_body in (
                ("definitiveLateDenial", audit_attempts[0], False),
                ("inFlightRetention", audit_attempts[1], True),
            ):
                cases[name] = _qualify_expired_job(
                    target, attempt, observer, directory, configure, withdraw, hold_body=hold_body
                )
        return cases
