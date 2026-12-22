from __future__ import annotations

import fcntl
import hashlib
import io
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Callable
from contextlib import redirect_stdout
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from scripts.providers.local_kind.minimal_demo.delegation import cli as minimal_delegation
from scripts.providers.local_kind.minimal_demo.delegation.policy import (
    ATTEMPT_LABEL,
    OWNER_LABEL,
    RECONCILER,
    load_operation,
    render,
)
from scripts.providers.local_kind.perfeng import CommandFailure, kubectl_denial
from scripts.providers.local_kind.profile import (
    LABEL,
    MINIMAL_PROFILE,
    RegisteredKindTarget,
    Target,
)


class MinimalDelegationTests(unittest.TestCase):
    def test_registered_qualification_reuses_bootstrap_storage_or_creates_fresh_storage(self):
        for installed in (False, True):
            with self.subTest(installed=installed), tempfile.TemporaryDirectory() as directory:
                target = RegisteredKindTarget(
                    "qual-recovery",
                    "provider-sandbox",
                    registration="qualification/provider-sandbox",
                    kube_system_uid="cluster-uid",
                    evidence=Path(directory),
                    delegation_audit_policy=Path(directory) / "audit.json" if installed else None,
                )
                storage_class = minimal_delegation.database_assets.storage_class(target)
                storage_class["metadata"]["uid"] = "bootstrap-storage-uid"

                inventory = {"items": [storage_class] if installed else []}
                elapsed = [0]

                def finish_launch_gate(*args, audit_attempts, elapsed=elapsed):
                    if audit_attempts:
                        # Exercise the remaining budget after serial windows and command overhead.
                        elapsed[0] = 700
                        minimal_delegation.runtime.remaining_timeout(1)
                    return {}

                with (
                    patch.object(
                        minimal_delegation.runtime.time,
                        "monotonic",
                        lambda elapsed=elapsed: elapsed[0],
                    ),
                    patch.object(
                        minimal_delegation.database_runtime,
                        "kube",
                        return_value=json.dumps(inventory),
                    ),
                    patch.object(minimal_delegation, "install_group") as create_fixtures,
                    patch.object(minimal_delegation.probe, "create"),
                    patch.object(minimal_delegation, "configure_recorded"),
                    patch.object(minimal_delegation, "verify_attempt_observer"),
                    patch.object(
                        minimal_delegation.probe,
                        "prove_launch_gate",
                        side_effect=finish_launch_gate,
                    ),
                    patch.object(minimal_delegation, "inspect"),
                    patch.object(
                        minimal_delegation,
                        "kube",
                        return_value='{"metadata":{"uid":"cluster-uid"}}',
                    ),
                ):
                    receipt = minimal_delegation.qualify_registered(target, "cluster-uid")

                self.assertEqual(receipt["outcome"], "qualified")
                writes = create_fixtures.call_args.args[1]
                storage_writes = [
                    item["metadata"]["name"] for item in writes if item["kind"] == "StorageClass"
                ]
                self.assertEqual(storage_writes, [] if installed else ["local-retained"])
                if installed:
                    self.assertEqual(
                        receipt["reusedStorageClass"],
                        {"name": "local-retained", "uid": "bootstrap-storage-uid"},
                    )

    def test_registered_qualification_refuses_foreign_or_drifted_storage_before_writes(self):
        target = RegisteredKindTarget(
            "qual-recovery",
            "provider-sandbox",
            registration="qualification/provider-sandbox",
            kube_system_uid="cluster-uid",
        )
        for cause, message in (
            ("owner", "Foreign, deleting or incompatible"),
            ("reclaimPolicy", "Retain semantics"),
            ("default", "exposure and placement options"),
        ):
            with self.subTest(cause=cause):
                storage_class = minimal_delegation.database_assets.storage_class(target)
                storage_class["metadata"]["uid"] = "bootstrap-storage-uid"
                if cause == "owner":
                    storage_class["metadata"]["labels"]["app.kubernetes.io/managed-by"] = "foreign"
                elif cause == "default":
                    storage_class["metadata"]["annotations"] = {
                        "storageclass.kubernetes.io/is-default-class": "true"
                    }
                else:
                    storage_class["reclaimPolicy"] = "Delete"

                with (
                    patch.object(
                        minimal_delegation.database_runtime,
                        "kube",
                        return_value=json.dumps(storage_class),
                    ),
                    patch.object(minimal_delegation, "install_group") as create_fixtures,
                    self.assertRaisesRegex(ValueError, message),
                ):
                    minimal_delegation.qualify_registered(target, "cluster-uid")

                create_fixtures.assert_not_called()

    def test_ordinary_delegation_matches_the_previous_provider_release(self):
        target = Target("qual-comparison", "default", Path("/tmp"), MINIMAL_PROFILE, 18443)
        operation = minimal_delegation.qualification_operation(target, "probe@sha256:" + "1" * 64)
        # Reviewed fixture digests from main at b53d522, before registered delegation.
        for name, output, expected in (
            (
                "base",
                render(target),
                "d0d1e55c43b158d15dbb92364f5b7661978ba2e02d37ee19c780cc43a9c6632b",
            ),
            (
                "attempt",
                render(target, operation),
                "6850f70fcc49cd3cd477aa815f560c38d5fa6cb9b2a8b4122ac983700b8ba771",
            ),
            (
                "job",
                operation.job(),
                "a70d8d0d200094c0996bd60b0dfb49e12b51a1db9a3f25abfaf1e9afafe0aaf4",
            ),
        ):
            with self.subTest(name=name):
                self.assertEqual(
                    hashlib.sha256(json.dumps(output, sort_keys=True).encode()).hexdigest(),
                    expected,
                )

    def test_configure_waits_for_the_reviewed_parameter_before_publishing_grants(self):
        with tempfile.TemporaryDirectory() as directory:
            target = RegisteredKindTarget(
                "qual-demo",
                "provider-sandbox",
                registration="qual-demo/sandbox",
                kube_system_uid="fixture-uid",
                evidence=Path(directory),
            )
            operation = minimal_delegation.qualification_operation(
                target, "probe@sha256:" + "1" * 64
            )
            policy = f"{target.consumer}-{operation.launcher}-job"

            def check(source):
                pending = True
                admitted = []
                grants = []

                def deny(name, reason):
                    stderr = (
                        f"ValidatingAdmissionPolicy '{name}' with binding '{name}' "
                        f"denied request: {reason}"
                    ).encode()
                    raise CommandFailure("kubectl refused", denial=kubectl_denial(stderr))

                def create(_target, args, documents):
                    nonlocal pending
                    self.assertIn("--dry-run=server", args)
                    document = documents[0]
                    kind = document["kind"]
                    if kind == "Job":
                        self.assertFalse(grants)
                        if pending:
                            pending = False
                            deny(
                                source,
                                "failed to configure binding: no params found for policy "
                                "binding with `Deny` parameterNotFoundAction",
                            )
                        if not document["metadata"].get("labels"):
                            deny(policy + "-marker", "reviewed attempt marker required")
                        account = document["spec"]["template"]["spec"]["serviceAccountName"]
                        if account == "default":
                            deny(policy, "reviewed service account required")
                        admitted.append(document)
                        return json.dumps(document)
                    if kind == "Service":
                        deny(f"{target.consumer}-demo-service", "NodePort refused")
                    self.assertEqual(kind, "PersistentVolumeClaim")
                    deny(f"{target.consumer}-database-storage-pvc", "claim refused")

                def install(_target, items):
                    grants.extend(item for item in items if item["kind"] == "RoleBinding")

                with (
                    patch.object(minimal_delegation, "check_prerequisites"),
                    patch.object(minimal_delegation, "preflight_attempt", return_value=False),
                    patch.object(minimal_delegation.database_runtime, "inventory", return_value={}),
                    patch.object(minimal_delegation, "inspect"),
                    patch.object(minimal_delegation, "install_group", side_effect=install),
                    patch.object(minimal_delegation.probe, "prove_routine_admission"),
                    patch.object(minimal_delegation.probe, "kube", side_effect=create),
                    patch.object(minimal_delegation.time, "sleep") as wait,
                ):
                    if source == policy:
                        minimal_delegation.configure(target, operation)
                        wait.assert_called_once_with(1)
                        self.assertEqual(admitted, [operation.job()])
                        self.assertTrue(grants)
                    else:
                        with self.assertRaises(CommandFailure):
                            minimal_delegation.configure(target, operation)
                        wait.assert_not_called()
                        self.assertFalse(admitted)
                        self.assertFalse(grants)

            for source in (policy, policy + "-foreign"):
                with self.subTest(source=source):
                    check(source)

    def test_offline_registered_job_uses_the_exact_kind_worker(self):
        reviewed = {
            "target": {
                "registration": "qual-demo/sandbox",
                "clusterName": "provider-sandbox",
                "kubeSystemUid": "original-uid",
            },
            "namespace": "qual-demo-apps",
            "name": "neutral-attempt",
            "deadlineSeconds": 60,
            "podSpec": {
                "containers": [
                    {
                        "name": "operation",
                        "image": "probe@sha256:" + "1" * 64,
                        "resources": {
                            "requests": {"cpu": "50m", "memory": "64Mi"},
                            "limits": {"cpu": "100m", "memory": "64Mi"},
                        },
                    }
                ]
            },
            "observer": {"kind": "User", "name": "deployment-observer"},
        }
        with tempfile.TemporaryDirectory() as directory:
            operation = Path(directory) / "reviewed.json"
            operation.write_text(json.dumps(reviewed))
            output = io.StringIO()
            with redirect_stdout(output):
                result = minimal_delegation.main(
                    [
                        "job",
                        "--consumer",
                        "qual-demo",
                        "--registered-cluster",
                        "provider-sandbox",
                        "--operation",
                        str(operation),
                    ]
                )
            self.assertEqual(result, 0, output.getvalue())
            job = json.loads(output.getvalue())
            self.assertEqual(
                job["spec"]["template"]["spec"]["nodeSelector"],
                {"kubernetes.io/hostname": "provider-sandbox-worker"},
            )
            self.assertIs(job["spec"]["template"]["spec"]["automountServiceAccountToken"], False)
            self.assertEqual(job["metadata"]["namespace"], "qual-demo-apps")

    def test_registered_preview_reviews_a_gated_window_with_an_exact_observer(self):
        target = RegisteredKindTarget(
            "qual-demo",
            "provider-sandbox",
            registration="qual-demo/sandbox",
            kube_system_uid="original-uid",
        )
        reviewed = {
            "target": target.reviewed_identity(),
            "name": "neutral-attempt",
            "namespace": "qual-demo-apps",
            "deadlineSeconds": 60,
            "launchWindowSeconds": 120,
            "observer": {"kind": "User", "name": "deployment-observer"},
            "podSpec": {
                "containers": [
                    {
                        "name": "operation",
                        "image": "probe@sha256:" + "1" * 64,
                        "resources": {
                            "requests": {"cpu": "50m", "memory": "64Mi"},
                            "limits": {"cpu": "100m", "memory": "64Mi"},
                        },
                    }
                ],
            },
        }
        operation = load_operation(target, reviewed)
        preview = minimal_delegation.preview(target, "configure", operation)["operation"]
        self.assertEqual(preview["launchWindowSeconds"], 120)
        self.assertNotEqual(
            operation.digest,
            load_operation(target, {**reviewed, "launchWindowSeconds": 121}).digest,
        )
        for invalid in (
            {key: value for key, value in reviewed.items() if key != "observer"},
            {**reviewed, "launchWindowSeconds": True},
            {**reviewed, "launchWindowSeconds": 0},
        ):
            with self.assertRaisesRegex(ValueError, "launch window"):
                load_operation(target, invalid)

    def test_registered_gate_requires_a_live_private_channel_before_preparation(self):
        target = RegisteredKindTarget(
            "qual-demo",
            "provider-sandbox",
            registration="qual-demo/sandbox",
            kube_system_uid="original-uid",
        )
        with tempfile.TemporaryDirectory() as directory:
            reviewed = Path(directory) / "reviewed.json"
            reviewed.write_text(
                json.dumps(
                    {
                        "target": target.reviewed_identity(),
                        "name": "neutral-attempt",
                        "namespace": "qual-demo-apps",
                        "deadlineSeconds": 60,
                        "launchWindowSeconds": 120,
                        "observer": {"kind": "User", "name": "deployment-observer"},
                        "podSpec": {
                            "containers": [
                                {
                                    "name": "operation",
                                    "image": "probe@sha256:" + "1" * 64,
                                    "resources": {
                                        "requests": {"cpu": "50m", "memory": "64Mi"},
                                        "limits": {"cpu": "100m", "memory": "64Mi"},
                                    },
                                }
                            ]
                        },
                    }
                )
            )
            lock = Path(directory) / "target.lock"
            result = subprocess.run(
                [
                    "bash",
                    "-c",
                    'exec 9>"$1"; shift; exec "$@"',
                    "lock",
                    str(lock),
                    sys.executable,
                    "-c",
                    "from scripts.providers.local_kind.minimal_demo.delegation.cli import "
                    "registered_main; raise SystemExit(registered_main())",
                    "configure",
                    target.consumer,
                    target.name,
                    "qual-demo/sandbox",
                    "1" * 40,
                    directory,
                    "/unused",
                    "original-uid",
                    str(reviewed),
                ],
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"live readiness descriptor", result.stderr)
            self.assertEqual(list(Path(directory).glob("*.delegation-configure-*.json")), [])

    def test_registered_attempt_refuses_another_registration_or_replacement_cluster(self):
        reviewed = {
            "target": {
                "registration": "qual-demo/sandbox",
                "clusterName": "provider-sandbox",
                "kubeSystemUid": "original-uid",
            },
            "namespace": "qual-demo-apps",
            "name": "neutral-attempt",
            "deadlineSeconds": 60,
            "podSpec": {
                "containers": [
                    {
                        "name": "operation",
                        "image": "probe@sha256:" + "1" * 64,
                        "resources": {
                            "requests": {"cpu": "50m", "memory": "64Mi"},
                            "limits": {"cpu": "100m", "memory": "64Mi"},
                        },
                    }
                ],
            },
        }

        def select(registration, uid, name="provider-sandbox"):
            return RegisteredKindTarget(
                "qual-demo", name, registration=registration, kube_system_uid=uid
            )

        selected = select("qual-demo/sandbox", "original-uid")
        accepted = load_operation(selected, reviewed)
        preview = minimal_delegation.preview(selected, "configure", accepted)
        self.assertEqual(preview["operation"]["target"], reviewed["target"])
        self.assertEqual(
            load_operation(RegisteredKindTarget("qual-demo", selected.name), reviewed).digest,
            accepted.digest,
        )
        for replacement in (
            select("another/sandbox", "original-uid"),
            select("qual-demo/sandbox", "replacement-uid"),
            select("qual-demo/sandbox", "original-uid", name="another-sandbox"),
        ):
            with self.subTest(replacement=replacement):
                with self.assertRaisesRegex(ValueError, "reviewed Job target"):
                    load_operation(replacement, reviewed)
        separately_reviewed = {
            **reviewed,
            "target": {**reviewed["target"], "kubeSystemUid": "replacement-uid"},
        }
        self.assertNotEqual(
            load_operation(
                select("qual-demo/sandbox", "replacement-uid"), separately_reviewed
            ).digest,
            accepted.digest,
        )

    def test_registered_observer_keeps_the_target_locked_after_the_controller_stops(self):
        for stop in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(signal=stop), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                lock = root / "target.lock"
                ready = root / "watch.pid"
                kubectl = root / "kubectl"
                kubectl.write_text(
                    """#!/bin/bash
case "${*: -1}" in
  *watch=true*)
    trap '' TERM
    printf '%s\n' "$$" > "$WATCH_READY"
    exec /usr/bin/sleep 9
    ;;
  */jobs[?]*)
    printf '%s\n' '{"kind":"JobList","metadata":{"resourceVersion":"401"},"items":[]}'
    ;;
  name) /usr/bin/cat >/dev/null ;;
  *) exit 99 ;;
esac
"""
                )
                kubectl.chmod(0o700)
                with lock.open("w") as held:
                    fcntl.flock(held, fcntl.LOCK_EX)
                    controller = subprocess.Popen(
                        [
                            sys.executable,
                            "-c",
                            """
import os
import sys
from scripts import minimal_delegation as delegation

os.dup2(int(sys.argv.pop(1)), 9)

def run_watch(target, action, operation, uid):
    reviewed = delegation.qualification_operation(
        target,
        "probe@sha256:" + "1" * 64,
        observer={"kind": "ServiceAccount", "namespace": "deployment", "name": "observer"},
    )
    with delegation.runtime.deadline(4):
        return delegation.probe.run_job(target, reviewed)

delegation.operate = run_watch
raise SystemExit(delegation.registered_main())
""",
                            str(held.fileno()),
                            "health",
                            "qual-demo",
                            "registered-sandbox",
                            "qual-demo/sandbox",
                            "1" * 40,
                            str(root),
                            str(root / "kubeconfig"),
                            "fixture-uid",
                            "",
                        ],
                        env={
                            "PATH": f"{root}{os.pathsep}{os.defpath}",
                            "WATCH_READY": str(ready),
                        },
                        pass_fds=(held.fileno(),),
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                watch_stopped = False
                try:
                    until = time.monotonic() + 5
                    while (
                        not ready.exists()
                        and controller.poll() is None
                        and time.monotonic() < until
                    ):
                        time.sleep(0.02)
                    self.assertTrue(ready.exists(), "Fixture observer watch did not start")
                    controller.send_signal(stop)
                    if stop == signal.SIGKILL:
                        self.assertEqual(controller.wait(timeout=2), -stop)
                        with lock.open("r") as contender, self.assertRaises(BlockingIOError):
                            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    else:
                        self.assertEqual(controller.wait(timeout=3), 128 + stop)
                    with lock.open("r") as contender:
                        until = time.monotonic() + 7
                        while True:
                            try:
                                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                break
                            except BlockingIOError:
                                if time.monotonic() >= until:
                                    raise
                                time.sleep(0.02)
                    watch_stopped = True
                finally:
                    if controller.poll() is None:
                        controller.kill()
                        controller.wait(timeout=2)
                    if not watch_stopped and ready.exists():
                        try:
                            os.kill(int(ready.read_text()), signal.SIGKILL)
                        except ProcessLookupError:
                            pass

    def test_neutral_job_uses_observer_uid_from_the_pre_submit_list_version(self):
        target = Target("qual-demo", "default", Path("/tmp"), MINIMAL_PROFILE, 18443)
        operation = minimal_delegation.qualification_operation(
            target,
            "probe@sha256:" + "1" * 64,
            observer={"kind": "ServiceAccount", "namespace": "deployment", "name": "observer"},
        )
        submitted = False
        observing = Event()
        launched = Event()
        observed_uid = "server-assigned-uid"
        job = operation.job()
        job["metadata"]["uid"] = observed_uid
        job["status"] = {"succeeded": 1}
        actions = []
        observer = "--as=system:serviceaccount:deployment:observer"

        def api(_target, args, documents=None, **_kwargs):
            nonlocal submitted
            if "--raw" in args:
                self.assertIn(observer, args)
                uri = urlsplit(args[args.index("--raw") + 1])
                self.assertTrue(
                    uri.path.startswith(f"/apis/batch/v1/namespaces/{operation.namespace}/jobs")
                )
                if uri.path.endswith("/" + operation.name):
                    self.assertTrue(submitted)
                    actions.append("get")
                    return json.dumps(job)
                query = parse_qs(uri.query)
                self.assertEqual(query["fieldSelector"], [f"metadata.name={operation.name}"])
                if query.get("watch") == ["true"]:
                    self.assertFalse(submitted)
                    self.assertEqual(query["resourceVersion"], ["401"])
                    actions.append("watch")
                    observing.set()
                    self.assertTrue(launched.wait(3))
                    return json.dumps({"type": "ADDED", "object": job}) + "\n"
                self.assertFalse(submitted)
                actions.append("list")
                return '{"kind":"JobList","metadata":{"resourceVersion":"401"},"items":[]}'
            if "create" in args:
                self.assertFalse(submitted)
                self.assertTrue(observing.wait(3))
                self.assertNotIn(observer, args)
                self.assertEqual(documents, [operation.job()])
                submitted = True
                actions.append("submit")
                launched.set()
                self.assertEqual(args[-2:], ["-o", "name"])
                return "job.batch/delegation-job-probe\n"
            if "wait" in args:
                return ""
            if "job" in args:
                return json.dumps(job)
            self.assertIn(f"batch.kubernetes.io/controller-uid={observed_uid}", args)
            pod = {
                "metadata": {
                    "uid": "exact-pod",
                    "ownerReferences": [{"controller": True, "uid": observed_uid}],
                },
                "spec": {**operation.pod, "nodeName": target.name + "-worker"},
                "status": {
                    "phase": "Succeeded",
                    "containerStatuses": [
                        {"restartCount": 0, "state": {"terminated": {"exitCode": 0}}}
                    ],
                },
            }
            return json.dumps({"items": [pod]})

        with patch.object(minimal_delegation.probe, "kube", side_effect=api):
            evidence = minimal_delegation.probe.run_job(target, operation)
        self.assertEqual(actions, ["list", "watch", "submit", "get"])
        self.assertEqual(evidence["jobUID"], observed_uid)
        self.assertEqual(evidence["observer"]["baselineResourceVersion"], "401")

    def test_provider_preparation_reports_the_failure_that_closed_readiness(self):
        target = RegisteredKindTarget(
            "qual-demo",
            "provider-sandbox",
            registration="qual-demo/sandbox",
            kube_system_uid="cluster-uid",
        )
        operation = minimal_delegation.qualification_operation(target, "probe@sha256:" + "1" * 64)
        failed = CommandFailure("Typed provider failure", timed_out=True)

        def prepare(*args, **kwargs):
            raise failed

        with (
            self.assertRaises(CommandFailure) as result,
            minimal_delegation.probe._preparing(target, operation, prepare),
        ):
            self.fail("Failed preparation furnished a challenge")
        self.assertIs(result.exception, failed)

    def test_scoped_watch_disconnect_or_error_closes_the_readiness_peer(self):
        target = RegisteredKindTarget(
            "qual-demo",
            "provider-sandbox",
            registration="qual-demo/sandbox",
            kube_system_uid="cluster-uid",
            kubeconfig=Path("/fixture"),
        )
        operation = minimal_delegation.qualification_operation(target, "probe@sha256:" + "1" * 64)
        bookmark = {
            "type": "BOOKMARK",
            "object": {
                "metadata": {
                    "resourceVersion": "301",
                    "annotations": {"k8s.io/initial-events-end": "true"},
                }
            },
        }
        popen = subprocess.Popen

        def check(trailing):

            def kubectl(_command, **kwargs):
                kwargs["stdin"] = subprocess.PIPE
                child = popen(
                    [
                        sys.executable,
                        "-c",
                        f"import sys, time; print({json.dumps(bookmark)!r}, flush=True); "
                        f"sys.stdin.read(1); {trailing}",
                    ],
                    **kwargs,
                )
                processes.append(child)
                return child

            processes = []
            provider, observer = socket.socketpair()
            with (
                provider,
                observer,
                patch.object(minimal_delegation.probe.subprocess, "Popen", side_effect=kubectl),
                minimal_delegation.probe._initial_watch(
                    target, operation, "250", readiness=observer
                ) as (require_live, initial),
            ):
                require_live()
                self.assertEqual(initial, bookmark)
                (child,) = processes
                assert child.stdin is not None
                child.stdin.write(b"1")
                child.stdin.flush()
                provider.settimeout(2)
                self.assertEqual(provider.recv(1), b"")
                with self.assertRaisesRegex(ValueError, "watch"):
                    require_live()
            self.assertIsNotNone(child.poll())

        for trailing in ("", 'print(\'{"type":"ERROR"}\', flush=True); time.sleep(20)'):
            with self.subTest(trailing=trailing):
                check(trailing)

    def test_neutral_impersonation_denial_uses_the_scoped_native_review(self):
        target = RegisteredKindTarget(
            "qual-demo",
            "provider-sandbox",
            registration="qual-demo/sandbox",
            kube_system_uid="fixture-uid",
            evidence=Path("/fixture"),
        )

        def review(client, args, documents):
            self.assertIs(client, target)
            self.assertEqual(args, ["create", "-f", "-", "-o", "json"])
            self.assertEqual(
                documents,
                [
                    {
                        "apiVersion": "authorization.k8s.io/v1",
                        "kind": "SelfSubjectAccessReview",
                        "spec": {
                            "resourceAttributes": {
                                "verb": "impersonate",
                                "group": "",
                                "resource": "serviceaccounts",
                                "namespace": "deployment",
                                "name": "observer",
                            }
                        },
                    }
                ],
            )
            return json.dumps({"kind": "SelfSubjectAccessReview", "status": status})

        for status in (
            {"allowed": False},
            {"allowed": True},
            {"allowed": False, "evaluationError": "incomplete verdict"},
        ):
            with (
                self.subTest(status=status),
                patch.object(minimal_delegation.probe, "kube", side_effect=review),
            ):
                if status == {"allowed": False}:
                    minimal_delegation.probe._deny_impersonation(target, "deployment", "observer")
                else:
                    with self.assertRaisesRegex(ValueError, "impersonat|evaluation"):
                        minimal_delegation.probe._deny_impersonation(
                            target, "deployment", "observer"
                        )

    def test_observer_scope_requires_typed_denial_for_the_exact_raw_request(self):
        target = Target(
            "qual-demo",
            "default",
            Path(self.enterContext(tempfile.TemporaryDirectory())),
            MINIMAL_PROFILE,
            18443,
        )
        operation = minimal_delegation.qualification_operation(
            target,
            "probe@sha256:" + "1" * 64,
            observer={"kind": "ServiceAccount", "namespace": "deployment", "name": "observer"},
        )
        reviews = []

        def access_review(_target, _args, *, input_data):
            reviews.append(json.loads(input_data))
            return '{"status": {"allowed": true}}'

        forbidden = CommandFailure("kubectl refused", denial=("authorization", "forbidden"))

        def raw_request(_target, args, **_kwargs):
            self.assertIn(
                f"/apis/batch/v1/namespaces/{operation.namespace}/jobs/other-delegation-job",
                args,
            )
            raise forbidden

        with (
            patch.object(minimal_delegation.probe, "kube", side_effect=raw_request),
            patch.object(minimal_delegation.runtime, "command", side_effect=access_review),
            self.assertRaisesRegex(ValueError, "SubjectAccessReview"),
        ):
            minimal_delegation.probe.prove_observer_scope(target, operation, "foreign")
        self.assertEqual(
            [review["spec"]["resourceAttributes"] for review in reviews],
            [
                {
                    "verb": "get",
                    "resource": "jobs",
                    "group": "batch",
                    "namespace": operation.namespace,
                    "name": "other-delegation-job",
                }
            ],
        )

    def test_observer_revocation_checks_the_selector_scope_and_refuses_a_timed_out_watch(self):
        target = Target(
            "qual-demo",
            "default",
            Path(self.enterContext(tempfile.TemporaryDirectory())),
            MINIMAL_PROFILE,
            18443,
        )
        operation = minimal_delegation.qualification_operation(
            target,
            "probe@sha256:" + "1" * 64,
            observer={"kind": "ServiceAccount", "namespace": "deployment", "name": "observer"},
        )
        scopes = []
        watch_timeout = False

        def access_review(_target, _args, *, input_data):
            scopes.append(json.loads(input_data)["spec"]["resourceAttributes"])
            return '{"status": {"allowed": false}}'

        def raw_request(_target, args, **_kwargs):
            url = urlsplit(args[args.index("--raw") + 1])
            options = parse_qs(url.query)
            if options:
                self.assertEqual(options["fieldSelector"], [f"metadata.name={operation.name}"])
            if options.get("watch") == ["true"] and watch_timeout:
                raise CommandFailure("watch deadline exhausted", timed_out=True)
            raise CommandFailure("kubectl refused", denial=("authorization", "forbidden"))

        with (
            patch.object(minimal_delegation.probe, "kube", side_effect=raw_request),
            patch.object(minimal_delegation.runtime, "command", side_effect=access_review),
        ):
            minimal_delegation.probe.prove_observer_revoked(target, operation)
            self.assertEqual([scope["verb"] for scope in scopes], ["get", "get", "list", "watch"])
            self.assertTrue(
                all(
                    scope["name"] == operation.name
                    and scope["namespace"] == operation.namespace
                    and scope["resource"] == "jobs"
                    and scope["group"] == "batch"
                    for scope in scopes
                )
            )
            watch_timeout = True
            scopes.clear()
            with self.assertRaisesRegex(CommandFailure, "watch deadline exhausted"):
                minimal_delegation.probe.prove_observer_revoked(target, operation)
            self.assertEqual([scope["verb"] for scope in scopes], ["get", "get", "list"])

    def test_withdrawal_refuses_an_inflight_job_and_does_not_regrant_an_unused_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Target("qual-demo", "default", Path(directory), MINIMAL_PROFILE, 18443)
            target.directory.mkdir(mode=0o700)
            operation = minimal_delegation.qualification_operation(
                target,
                "probe@sha256:" + "1" * 64,
                observer={"kind": "ServiceAccount", "namespace": "deployment", "name": "observer"},
            )
            job = operation.job()
            uid = "b3be3cd3-9b8e-4681-9132-ce9e9a78526f"
            job["metadata"]["uid"] = uid
            job["spec"].update(
                suspend=False,
                manualSelector=False,
                completionMode="NonIndexed",
                selector={"matchLabels": {"batch.kubernetes.io/controller-uid": uid}},
            )
            job["spec"]["template"]["metadata"]["labels"].update(
                {
                    "batch.kubernetes.io/controller-uid": uid,
                    "batch.kubernetes.io/job-name": operation.name,
                    "controller-uid": uid,
                    "job-name": operation.name,
                }
            )
            job_raw = json.dumps(job)
            objects = {}
            for item in render(target, operation):
                key = minimal_delegation.reference(item)
                item["metadata"].update(
                    uid="uid-" + "-".join(x for x in key if x), resourceVersion="99"
                )
                objects[key] = item
            deleted = []
            interrupt = True
            path = minimal_delegation.withdrawal_path(target, operation)

            def delete(_target, args, *, input_data):
                nonlocal interrupt, job_raw
                endpoint = args[args.index("--raw") + 1]
                preconditions = json.loads(input_data)["preconditions"]
                found = next(
                    key
                    for key, item in objects.items()
                    if endpoint.endswith("/" + key[1])
                    and item["metadata"]["uid"] == preconditions["uid"]
                )
                self.assertEqual(preconditions["resourceVersion"], "99")
                deleted.append(found)
                objects.pop(found)
                if found[:2] == ("RoleBinding", operation.observer_binding) and interrupt:
                    interrupt = False
                    raise OSError("interrupted after observer binding deletion")
                if found == ("RoleBinding", operation.launcher, operation.namespace):
                    job_raw = json.dumps(job)
                return "{}"

            def cluster(_target, args):
                if args[:5] == ["-n", operation.namespace, "get", "job", operation.name]:
                    return job_raw
                if args[:4] == ["-n", operation.namespace, "get", "pods"]:
                    return '{"items": []}'
                self.fail(args)

            with (
                patch.object(minimal_delegation, "kube", side_effect=cluster),
                patch.object(minimal_delegation, "check_prerequisites"),
                patch.object(
                    minimal_delegation.database_runtime,
                    "inventory",
                    side_effect=lambda _, desired: {
                        key: objects[key]
                        for item in desired
                        if (key := minimal_delegation.reference(item)) in objects
                    },
                ),
                patch.object(minimal_delegation.probe, "allowed", return_value=False),
                patch.object(minimal_delegation.runtime, "command", side_effect=delete),
            ):
                with self.assertRaisesRegex(ValueError, "unused or terminal"):
                    minimal_delegation.withdraw(target, operation, "incarnation")
                self.assertEqual(deleted, [])
                job_raw = ""
                with self.assertRaisesRegex(ValueError, "unused or terminal"):
                    minimal_delegation.withdraw(target, operation, "incarnation")
                partial = json.loads(path.read_text())
                self.assertEqual(partial["lastCompletedPhase"], "launcher-revoked")
                self.assertEqual(partial["jobUID"], uid)
                with self.assertRaisesRegex(ValueError, "withdrawal"):
                    minimal_delegation.configure(target, operation)

                job["status"] = {"conditions": [{"type": "Complete", "status": "True"}]}
                replacement_uid = "terminal-replacement-uid"
                job_raw = json.dumps(job).replace(uid, replacement_uid)
                with self.assertRaisesRegex(ValueError, "identity changed"):
                    minimal_delegation.withdraw(target, operation, "incarnation")
                key = "RoleBinding", operation.observer_binding, operation.namespace
                original_binding = objects[key]

                job_raw = json.dumps(job)
                with self.assertRaisesRegex(OSError, "interrupted after observer binding deletion"):
                    minimal_delegation.withdraw(target, operation, "incarnation")
                self.assertNotIn(key, objects)
                interrupted = path.read_text()
                partial = json.loads(interrupted)
                self.assertEqual(partial["lastCompletedPhase"], "execution-rechecked")
                partial["lastCompletedPhase"] = "unknown"
                path.write_text(json.dumps(partial))
                with self.assertRaisesRegex(ValueError, "Withdrawal receipt does not match"):
                    minimal_delegation.withdraw(target, operation, "incarnation")
                path.write_text(interrupted)
                objects[key] = original_binding
                original_binding["metadata"]["uid"] = "replacement-uid"
                with self.assertRaisesRegex(ValueError, "replaced"):
                    minimal_delegation.withdraw(target, operation, "incarnation")
                self.assertIn(key, objects)
                objects.pop(key)
                receipt = minimal_delegation.withdraw(target, operation, "incarnation")
                self.assertEqual(receipt["outcome"], "withdrawn")
                self.assertEqual(receipt["lastCompletedPhase"], "completion")
                self.assertEqual(receipt["jobUID"], uid)
                self.assertEqual(
                    deleted,
                    [
                        ("RoleBinding", operation.launcher, operation.namespace),
                        ("RoleBinding", operation.observer_binding, operation.namespace),
                    ],
                )
                for kind in ("ValidatingAdmissionPolicyBinding", "PodTemplate", "ServiceAccount"):
                    self.assertTrue(
                        any(
                            item["kind"] == kind
                            and item["metadata"]["labels"][OWNER_LABEL] == operation.launcher
                            for item in objects.values()
                        )
                    )
                self.assertEqual(
                    minimal_delegation.withdraw(target, operation, "incarnation"), receipt
                )
                with self.assertRaisesRegex(ValueError, "withdrawal"):
                    minimal_delegation.configure(target, operation)

    def test_gated_withdrawal_retains_observation_until_the_late_job_is_accounted_for(self):
        with tempfile.TemporaryDirectory() as directory:
            target = RegisteredKindTarget(
                "qual-demo",
                "provider-sandbox",
                registration="qual-demo/sandbox",
                kube_system_uid="cluster-uid",
                evidence=Path(directory),
            )
            operation = minimal_delegation.qualification_operation(
                target,
                "probe@sha256:" + "1" * 64,
                observer={"kind": "User", "name": "deployment-observer"},
                launch_window_seconds=120,
            )
            bindings = minimal_delegation.attempt_bindings(target, operation)
            observer = next(
                item for item in bindings if item["metadata"]["name"] == operation.observer_binding
            )
            stamp = {"uid": "observer-uid", "creationTimestamp": "2026-03-10T12:00:00Z"}
            observer["metadata"].update(stamp, resourceVersion="99")
            key = minimal_delegation.reference(observer)
            present = {key: observer}
            gate = minimal_delegation.launch_gate
            gate.record(
                gate.receipt_path(target, operation),
                {
                    **minimal_delegation.gate_identity(target, operation, "cluster-uid"),
                    "launchGate": {
                        "durationSeconds": 120,
                        "observerBinding": stamp,
                        "cutoff": "2026-03-10T12:02:00Z",
                        "activationIntent": {"verifiedAt": "2026-03-10T12:00:02Z"},
                    },
                },
            )
            late_uid = None

            def read_job(*_):
                return {"metadata": {"uid": late_uid}} if late_uid is not None else None

            def execution(*_):
                return {"jobUID": late_uid, "podUIDs": ["pod-uid"] if late_uid else []}

            def inventory(_, items):
                keys = map(minimal_delegation.reference, items)
                return {item: present[item] for item in keys if item in present}

            def delete(_, item):
                del present[minimal_delegation.reference(item)]

            with (
                patch.object(minimal_delegation.database_runtime, "inventory", inventory),
                patch.object(minimal_delegation, "attempt_job", read_job),
                patch.object(minimal_delegation, "withdrawal_job", execution),
                patch.object(minimal_delegation, "delete_attempt_binding", side_effect=delete),
                patch.object(minimal_delegation.probe, "allowed", return_value=False),
            ):
                with self.assertRaisesRegex(ValueError, "submission remains unresolved"):
                    minimal_delegation.withdraw(target, operation, "cluster-uid")
                self.assertIn(key, present)
                path = minimal_delegation.withdrawal_path(target, operation)
                partial = json.loads(path.read_text())
                self.assertEqual(partial["lastCompletedPhase"], "launcher-revoked")
                partial["lastCompletedPhase"] = "execution-rechecked"
                path.write_text(json.dumps(partial))

                with self.assertRaisesRegex(ValueError, "submission remains unresolved"):
                    minimal_delegation.withdraw(target, operation, "cluster-uid")
                self.assertIn(key, present)

                late_uid = "terminal-job-uid"
                receipt = minimal_delegation.withdraw(target, operation, "cluster-uid")
                self.assertEqual(receipt["jobUID"], late_uid)
                self.assertEqual(receipt["podUIDs"], ["pod-uid"])
                self.assertNotIn(key, present)

    def test_observer_is_opt_in_and_exact_job_authority_is_bound_to_the_review(self):
        target = Target("qual-demo", "default", Path("/tmp"), MINIMAL_PROFILE, 18443)
        reviewed = {
            "namespace": "qual-demo-apps",
            "name": "neutral-attempt",
            "deadlineSeconds": 60,
            "podSpec": {
                "containers": [
                    {
                        "name": "run",
                        "image": "probe@sha256:" + "1" * 64,
                        "resources": {
                            "requests": {"cpu": "50m", "memory": "64Mi"},
                            "limits": {"cpu": "100m", "memory": "64Mi"},
                        },
                    }
                ]
            },
        }
        subject = {"kind": "ServiceAccount", "namespace": "deployment", "name": "observer"}
        legacy = load_operation(target, reviewed)
        operation = load_operation(target, {**reviewed, "observer": subject})
        self.assertNotEqual(operation.digest, legacy.digest)
        self.assertEqual(
            legacy.digest, "sha256:0710ee191080bee6da77edf3c4f949230f3b1095ed499018a43a55013cca2f5b"
        )
        name = operation.launcher + "-observer"
        added = [item for item in render(target, operation) if item["metadata"]["name"] == name]
        self.assertEqual(len(added), 2)
        role, grant = added
        for item in added:
            self.assertEqual(item["metadata"]["namespace"], "qual-demo-apps")
            self.assertEqual(item["metadata"]["labels"][OWNER_LABEL], operation.launcher)
        self.assertEqual(
            role["rules"],
            [
                {
                    "apiGroups": ["batch"],
                    "resources": ["jobs"],
                    "verbs": ["get", "list", "watch"],
                    "resourceNames": ["neutral-attempt"],
                }
            ],
        )
        self.assertEqual(grant["subjects"], [subject])
        self.assertEqual(grant["roleRef"]["name"], name)
        self.assertFalse(
            any(item["metadata"]["name"].endswith("-observer") for item in render(target, legacy))
        )
        self.assertEqual(
            minimal_delegation.preview(target, "configure", operation)["operation"]["observer"],
            {"subject": subject, "roleBinding": name},
        )
        self.assertEqual(
            minimal_delegation.preview(target, "withdraw", operation)["resources"],
            [
                ("RoleBinding", name, operation.namespace),
                ("RoleBinding", operation.launcher, operation.namespace),
            ],
        )

    def test_launcher_receives_one_named_attempt_without_runtime_or_reconciler_authority(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Target("qual-demo", "default", Path(directory), MINIMAL_PROFILE, 18443)
            operation = load_operation(
                target,
                {
                    "namespace": "qual-demo-apps",
                    "name": "simulate-attempt-1",
                    "deadlineSeconds": 300,
                    "podSpec": {
                        "containers": [
                            {
                                "name": "run",
                                "image": "registry.example.test/probe@sha256:" + "1" * 64,
                                "resources": {
                                    "requests": {"cpu": "50m", "memory": "64Mi"},
                                    "limits": {"cpu": "100m", "memory": "128Mi"},
                                },
                            }
                        ]
                    },
                },
            )
            objects = render(target, operation)
        launcher = next(
            obj
            for obj in objects
            if obj["kind"] == "Role" and obj["metadata"]["name"] == operation.launcher
        )
        self.assertEqual(
            launcher["rules"],
            [
                {"apiGroups": ["batch"], "resources": ["jobs"], "verbs": ["create"]},
                {
                    "apiGroups": ["batch"],
                    "resources": ["jobs"],
                    "verbs": ["get"],
                    "resourceNames": ["simulate-attempt-1"],
                },
                {
                    "apiGroups": [""],
                    "resources": ["podtemplates"],
                    "verbs": ["get"],
                    "resourceNames": [operation.launcher],
                },
            ],
        )
        template = next(obj for obj in objects if obj["kind"] == "PodTemplate")
        self.assertEqual(template["template"]["spec"]["serviceAccountName"], operation.runtime)
        self.assertFalse(template["template"]["spec"]["automountServiceAccountToken"])
        self.assertTrue(
            all(
                subject["name"] != operation.runtime
                for obj in objects
                if obj["kind"] == "RoleBinding"
                for subject in obj["subjects"]
            )
        )
        binding = next(
            obj
            for obj in objects
            if obj["kind"] == "ValidatingAdmissionPolicyBinding"
            and obj["metadata"]["name"].endswith("-job")
        )
        self.assertEqual(binding["spec"]["paramRef"]["parameterNotFoundAction"], "Deny")
        self.assertEqual(binding["spec"]["paramRef"]["name"], operation.launcher)
        scope = {"matchLabels": {"kubernetes.io/metadata.name": "qual-demo-apps"}}
        self.assertEqual(
            binding["spec"]["matchResources"],
            {
                "namespaceSelector": scope,
                "objectSelector": {"matchLabels": {ATTEMPT_LABEL: operation.launcher}},
            },
        )
        policy = next(
            obj
            for obj in objects
            if obj["kind"] == "ValidatingAdmissionPolicy"
            and obj["metadata"]["name"].endswith("-job")
        )
        self.assertEqual(policy["spec"]["matchConstraints"]["namespaceSelector"], scope)

    def test_registered_routine_admission_uses_comparable_positive_resource_quantities(self):
        target = RegisteredKindTarget("qual-demo", "registered-sandbox")
        for controller in ("deployments", "statefulsets"):
            with self.subTest(controller=controller):
                policy = next(
                    document
                    for document in render(target)
                    if document["kind"] == "ValidatingAdmissionPolicy"
                    and document["metadata"]["name"] == f"qual-demo-demo-routine-{controller}"
                )
                validations = [item["expression"] for item in policy["spec"]["validations"]]
                allocation = next(
                    expression for expression in validations if "quantity(" in expression
                )
                self.assertIn("!has(dyn(object.spec.template.spec).overhead)", allocation)
                for field, resource, maximum in (
                    ("requests", "cpu", "'100m'"),
                    ("limits", "cpu", "'1'"),
                    (
                        "requests",
                        "memory",
                        "request.namespace == 'qual-demo-apps' ? '256Mi' : '512Mi'",
                    ),
                    ("limits", "memory", "request.namespace == 'qual-demo-apps' ? '512Mi' : '1Gi'"),
                ):
                    operand = (
                        f"quantity(dyn(object.spec.template.spec.containers[0].resources)"
                        f".{field}['{resource}'])"
                    )
                    self.assertIn(f"{operand}.isGreaterThan(quantity('0'))", allocation)
                    self.assertIn(f"!{operand}.isGreaterThan(quantity({maximum}))", allocation)

    def test_routine_roles_leave_secret_and_cloudnativepg_writes_to_the_operator(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Target("qual-demo", "default", Path(directory), MINIMAL_PROFILE, 18443)
            objects = render(target)
        roles = {
            obj["metadata"]["namespace"]: obj["rules"]
            for obj in objects
            if obj["kind"] == "Role" and obj["metadata"]["name"] == RECONCILER
        }
        for rules in roles.values():
            self.assertFalse(any("secrets" in rule["resources"] for rule in rules))
        database = next(r for r in roles["qual-demo-data"] if r["resources"] == ["clusters"])
        self.assertEqual(database["verbs"], ["get", "list", "watch"])
        for ns in ("qual-demo-apps", "qual-demo-demo-support"):
            workloads = next(r for r in roles[ns] if r["apiGroups"] == ["apps"])
            self.assertIn("create", workloads["verbs"])
            self.assertEqual(workloads["resources"], ["deployments", "statefulsets"])

    def test_configure_refuses_an_existing_attempt_grant_in_another_workload_namespace(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Target("qual-demo", "default", Path(directory), MINIMAL_PROFILE, 18443)
            operation = minimal_delegation.qualification_operation(
                target, "probe@sha256:" + "1" * 64
            )
            old = "demo-launch-" + "2" * 24

            def cluster(
                _target: Target, args: list[str], documents: list[dict] | None = None
            ) -> str:
                self.assertIsNone(documents)
                if args[:4] == ["-n", "qual-demo-data", "get", "rolebindings"]:
                    return json.dumps(
                        {
                            "items": [
                                {
                                    "metadata": {
                                        "name": old,
                                        "labels": {
                                            LABEL: target.consumer,
                                            OWNER_LABEL: old,
                                        },
                                    }
                                }
                            ]
                        }
                    )
                return '{"items": []}'

            with (
                patch.object(minimal_delegation, "kube", side_effect=cluster),
                patch.object(minimal_delegation, "check_prerequisites"),
                self.assertRaisesRegex(ValueError, "Another reviewed attempt"),
            ):
                minimal_delegation.configure(target, operation)

    def test_configure_refuses_an_incomplete_job_after_its_grant_was_withdrawn(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Target("qual-demo", "default", Path(directory), MINIMAL_PROFILE, 18443)
            operation = minimal_delegation.qualification_operation(
                target, "probe@sha256:" + "1" * 64
            )

            def cluster(_target: Target, args: list[str]) -> str:
                if args[:4] == ["-n", "qual-demo-data", "get", "jobs"]:
                    return json.dumps(
                        {
                            "items": [
                                {
                                    "metadata": {
                                        "name": "old-attempt",
                                        "labels": {
                                            ATTEMPT_LABEL: "demo-launch-" + "2" * 24,
                                        },
                                    },
                                    "status": {
                                        "conditions": [
                                            {"type": "SuccessCriteriaMet", "status": "True"}
                                        ]
                                    },
                                }
                            ]
                        }
                    )
                return '{"items": []}'

            with (
                patch.object(minimal_delegation, "kube", side_effect=cluster),
                patch.object(minimal_delegation, "check_prerequisites"),
                self.assertRaisesRegex(ValueError, "active or its outcome is incomplete"),
            ):
                minimal_delegation.configure(target, operation)

    def test_configure_observes_an_existing_exact_job_without_recreating_it_or_its_grant(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Target("qual-demo", "default", Path(directory), MINIMAL_PROFILE, 18443)
            operation = minimal_delegation.qualification_operation(
                target, "probe@sha256:" + "1" * 64
            )
            job = operation.job()
            uid = "b3be3cd3-9b8e-4681-9132-ce9e9a78526f"
            job["metadata"]["uid"] = uid
            spec = job["spec"]
            spec.update(
                suspend=False,
                manualSelector=False,
                completionMode="NonIndexed",
                selector={"matchLabels": {"batch.kubernetes.io/controller-uid": uid}},
            )
            spec["template"]["metadata"]["labels"].update(
                {
                    "batch.kubernetes.io/controller-uid": uid,
                    "batch.kubernetes.io/job-name": operation.name,
                    "controller-uid": uid,
                    "job-name": operation.name,
                }
            )
            spec["template"]["spec"]["serviceAccount"] = operation.runtime

            def cluster(_target: Target, args: list[str]) -> str:
                if args[:5] == ["-n", operation.namespace, "get", "job", operation.name]:
                    return json.dumps(job)
                return '{"items": []}'

            with (
                patch.object(minimal_delegation, "kube", side_effect=cluster),
                patch.object(minimal_delegation, "check_prerequisites"),
                patch.object(minimal_delegation.database_runtime, "inventory", return_value={}),
                patch.object(minimal_delegation, "inspect"),
                patch.object(minimal_delegation, "install_group") as install,
                patch.object(minimal_delegation.probe, "prove_routine_admission"),
                patch.object(minimal_delegation.probe, "denied") as denied,
                patch.object(minimal_delegation.probe, "create") as create,
            ):
                minimal_delegation.configure(target, operation)
                self.assertFalse(
                    any(
                        item["kind"] == "RoleBinding"
                        and item["metadata"]["name"] == operation.launcher
                        for call in install.call_args_list
                        for item in call.args[1]
                    )
                )
                self.assertFalse(
                    any(call.args[1]["kind"] == "Job" for call in denied.call_args_list)
                )
                create.assert_not_called()

                install.reset_mock()
                job["spec"]["template"]["spec"]["containers"][0]["args"] = ["different-command"]
                with self.assertRaisesRegex(ValueError, "differs from the exact reviewed attempt"):
                    minimal_delegation.configure(target, operation)
                install.assert_not_called()

    def test_configure_refuses_to_hand_off_a_used_attempt_without_the_observer_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Target("qual-demo", "default", Path(directory), MINIMAL_PROFILE, 18443)
            operation = minimal_delegation.qualification_operation(
                target,
                "probe@sha256:" + "1" * 64,
                observer={"kind": "User", "name": "deployment-observer"},
            )
            with (
                patch.object(minimal_delegation, "check_prerequisites"),
                patch.object(minimal_delegation, "preflight_attempt", return_value=True),
                patch.object(minimal_delegation.database_runtime, "inventory", return_value={}),
                patch.object(minimal_delegation, "inspect"),
                patch.object(minimal_delegation, "install_group") as install,
                patch.object(minimal_delegation.probe, "prove_routine_admission"),
                patch.object(minimal_delegation.probe, "denied"),
                self.assertRaisesRegex(ValueError, "observer binding"),
            ):
                minimal_delegation.configure(target, operation)
            install.assert_not_called()

    def test_configure_records_last_completed_phase_and_withholds_private_failure_details(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Target("qual-demo", "default", Path(directory), MINIMAL_PROFILE, 18443)
            target.directory.mkdir()

            def fail(
                _target: Target, _operation: object, *, checkpoint: Callable[[str], None]
            ) -> None:
                checkpoint("controls-installed")
                raise ValueError("private raw detail")

            with (
                patch.object(minimal_delegation, "configure", side_effect=fail),
                self.assertRaisesRegex(ValueError, "dependency-failure: delegation-configure"),
            ):
                minimal_delegation.configure_recorded(target, None, "test-incarnation")
            (path,) = target.directory.glob("*.delegation-configure-*.json")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            evidence = path.read_text()
            self.assertNotIn("private raw detail", evidence)
            data = json.loads(evidence)
            self.assertEqual(data["lastCompletedPhase"], "controls-installed")
            self.assertEqual(data["outcome"], "failed")

    def test_demo_delegation_is_not_rendered_for_existing_profiles(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Target("example", "default", Path(directory), "isolated-network-local", 18443)
            with self.assertRaisesRegex(ValueError, "minimal-demo"):
                render(target)

    def test_cli_job_uses_exact_reviewed_document_without_target_access(self):
        import contextlib
        import io
        import json
        from unittest.mock import patch

        from scripts.providers.local_kind.minimal_demo.delegation.cli import main

        with tempfile.TemporaryDirectory() as directory:
            spec = Path(directory) / "operation.json"
            spec.write_text(
                json.dumps(
                    {
                        "name": "manual-attempt-01",
                        "namespace": "qual-demo-data",
                        "deadlineSeconds": 90,
                        "podSpec": {
                            "containers": [
                                {
                                    "name": "run",
                                    "image": "registry.example.test/probe@sha256:" + "0" * 64,
                                    "command": ["probe", "--execute-one"],
                                    "resources": {
                                        "requests": {"cpu": "100m", "memory": "192Mi"},
                                        "limits": {"cpu": "1000m", "memory": "384Mi"},
                                    },
                                }
                            ]
                        },
                    }
                )
            )
            args = [
                "job",
                "--consumer",
                "qual-demo",
                "--docker-context",
                "default",
                "--state-root",
                directory,
                "--https-port",
                "18443",
                "--operation",
                str(spec),
            ]
            output = io.StringIO()
            with (
                contextlib.redirect_stdout(output),
                patch(
                    "scripts.providers.local_kind.runtime.command",
                    side_effect=AssertionError("live access"),
                ),
            ):
                self.assertEqual(main(args), 0)
            job = json.loads(output.getvalue())
            pod = job["spec"]["template"]["spec"]
            self.assertEqual(job["metadata"]["name"], "manual-attempt-01")
            self.assertEqual(job["metadata"]["namespace"], "qual-demo-data")
            self.assertEqual(job["spec"]["backoffLimit"], 0)
            self.assertEqual(job["spec"]["activeDeadlineSeconds"], 90)
            self.assertEqual(pod["nodeSelector"]["k8s-infrastructure.io/role"], "worker")
            self.assertEqual(pod["containers"][0]["command"], ["probe", "--execute-one"])

            oversized = json.loads(spec.read_text())
            oversized["podSpec"]["containers"][0]["resources"]["requests"]["memory"] = "193Mi"
            spec.write_text(json.dumps(oversized))
            with contextlib.redirect_stdout(io.StringIO()) as refusal:
                self.assertEqual(main(args), 1)
            self.assertIn("exceeds its namespace allocation", refusal.getvalue())
