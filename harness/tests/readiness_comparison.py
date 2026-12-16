"""Opt-in native wait comparison against credential-free loopback recordings."""

import json
import os
import subprocess
import time
import unittest
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

from src.k8s_infrastructure_provider import Readiness


def replay(kind, transition, *, local=False):
    """Serve discovery, one named GET and a watch with initial events and a bookmark."""
    group = "argoproj.io/v1alpha1" if kind == "Workflow" else "apps/v1"
    api, version = group.split("/")
    info = dict(groupVersion=group, version=version)
    resource = kind.lower()
    discovery = {
        "/api": dict(kind="APIVersions", versions=["v1"]),
        "/api/v1": dict(kind="APIResourceList", groupVersion="v1", resources=[]),
        "/apis": dict(
            kind="APIGroupList", groups=[dict(name=api, versions=[info], preferredVersion=info)]
        ),
        f"/apis/{group}": dict(
            kind="APIResourceList",
            groupVersion=group,
            resources=[
                dict(
                    kind=kind,
                    name=resource + "s",
                    singularName=resource,
                    namespaced=True,
                    verbs=["get", "list", "watch"],
                )
            ],
        ),
    }
    path = f"/apis/{group}/namespaces/sample/{resource}s"
    calls = []
    done = Event()

    def observation(current):
        metadata = dict(
            name="probe",
            namespace="sample",
            uid="uid",
            generation=2,
            resourceVersion="2" if current else "1",
        )
        status: dict[str, object]
        if kind == "Workflow":
            status = dict(phase=transition if current else "Running")
        elif kind == "DaemonSet":
            status = dict(
                observedGeneration=2 if current else 1,
                desiredNumberScheduled=2,
                currentNumberScheduled=2,
                numberReady=2,
                numberAvailable=2,
                updatedNumberScheduled=2,
            )
        else:
            status = dict(
                observedGeneration=2 if current else 1,
                replicas=1,
                updatedReplicas=1,
                availableReplicas=1,
            )
            if current and transition == "Failed":
                status["conditions"] = [
                    dict(type="Progressing", status="False", reason="ProgressDeadlineExceeded")
                ]
        return dict(
            apiVersion=group,
            kind=kind,
            metadata=metadata,
            status=status,
            spec=dict(updateStrategy=dict(type="OnDelete"))
            if kind == "DaemonSet"
            else dict(replicas=1),
        )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            route = urlsplit(self.path)
            query = parse_qs(route.query)
            watch = route.path == path and query.get("watch") == ["true"]
            reconnect = watch and transition == "Reconnect" and "watch" not in calls
            if route.path in discovery:
                records = [discovery[route.path]]
            elif route.path == path + "/probe":
                calls.append("get")
                records = [observation(len(calls) > 1)]
            elif watch and query.get("fieldSelector") == ["metadata.name=probe"]:
                calls.append("watch")
                bookmark = observation(False)
                bookmark["metadata"]["annotations"] = {"k8s.io/initial-events-end": "true"}
                records = [
                    dict(type="ADDED", object=observation(False)),
                    dict(type="BOOKMARK", object=bookmark),
                ]
                if transition != "Timeout" and not reconnect:
                    records.append(
                        dict(
                            type="DELETED" if transition == "Deleted" else "MODIFIED",
                            object=observation(True),
                        )
                    )
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            for record in records:
                self.wfile.write((json.dumps(record) + "\n").encode())
            if watch and not reconnect:
                done.wait(6)

    with TemporaryDirectory() as root, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        config = Path(root) / "config"
        config.write_text(
            json.dumps(
                dict(
                    apiVersion="v1",
                    kind="Config",
                    clusters=[
                        dict(
                            name="fake",
                            cluster=dict(server=f"http://127.0.0.1:{server.server_port}"),
                        )
                    ],
                    contexts=[dict(name="fixture", context=dict(cluster="fake"))],
                )
            )
        )
        prefix = [
            "kubectl",
            "--cache-dir",
            root,
            "--kubeconfig",
            str(config),
            "--context",
            "fixture",
            "--request-timeout=30s",
        ]

        def run(args):
            processes.append(args)
            return subprocess.check_output(
                prefix + args, stderr=subprocess.PIPE, timeout=6, text=True, env=environment
            )

        environment = {"PATH": os.environ["PATH"], "HOME": root, "KUBECTL_KUBERC": "false"}
        processes = []
        start = time.monotonic()
        try:
            if local:
                observer = Readiness(run, lambda _: nullcontext())
                if kind == "Workflow":
                    observer.workflow("sample", "probe")
                else:
                    observer.controller(observation(False))
            else:
                args = (
                    ["wait", "--for=jsonpath={.status.phase}=Succeeded"]
                    if kind == "Workflow"
                    else ["rollout", "status"]
                )
                limit = 4 if transition == "Reconnect" else 1
                run(["-n", "sample", *args, resource + "/probe", f"--timeout={limit}s"])
            outcome = "ok"
        except subprocess.CalledProcessError as error:
            outcome = error.stderr
        except ValueError as error:
            outcome = str(error)
        finally:
            done.set()
            elapsed = time.monotonic() - start
            server.shutdown()
        print(
            kind,
            transition,
            "local" if local else "native",
            len(processes),
            calls,
            round(elapsed, 3),
        )
        return calls, outcome


class NativeWaitTests(unittest.TestCase):
    def test_native_transcripts(self):
        for kind, state, expected in (
            ("Workflow", "Succeeded", "ok"),
            ("Workflow", "Failed", "timed out"),
            ("Deployment", "Ready", "ok"),
            ("Deployment", "Failed", "progress deadline"),
            ("Deployment", "Deleted", "deleted"),
            ("Deployment", "Reconnect", "ok"),
            ("Deployment", "Timeout", "timed out"),
            ("DaemonSet", "Ready", "RollingUpdate"),
        ):
            with self.subTest(kind=kind, state=state):
                calls, output = replay(kind, state)
                self.assertEqual(
                    calls, ["get", "watch", "watch"] if state == "Reconnect" else ["get", "watch"]
                )
                self.assertIn(expected, output)

    def test_local_daemonset(self):
        calls, output = replay("DaemonSet", "Ready", local=True)
        self.assertEqual((calls, output), (["get", "get"], "ok"))

    def test_local_workflow(self):
        for state, expected in (("Succeeded", "ok"), ("Failed", "ended Failed")):
            calls, output = replay("Workflow", state, local=True)
            self.assertEqual(calls, ["get", "get"])
            self.assertIn(expected, output)
