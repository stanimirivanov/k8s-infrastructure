"""Replay kind v0.31.0 Docker argv without a daemon or a real node."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import bounded_docker
from scripts.providers.local_kind import runtime
from scripts.providers.local_kind.profile import Target

IMAGE = (
    "kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f"
)
NODE_ID = "c" * 64
# Linux IPv4, no proxy, native cgroup v2. Independent of the adapter's conversion.
RUN = (
    """run --name sample-local-worker --hostname sample-local-worker
--label io.x-k8s.kind.role=worker --privileged --security-opt seccomp=unconfined
--security-opt apparmor=unconfined --tmpfs /tmp --tmpfs /run --volume /var
--volume /lib/modules:/lib/modules:ro -e KIND_EXPERIMENTAL_CONTAINERD_SNAPSHOTTER
--detach --tty --label io.x-k8s.kind.cluster=sample-local --net kind
--restart=on-failure:1 --init=false --cgroupns=private""".split()
    + [IMAGE]
)


class CreationTests(unittest.TestCase):
    create = staticmethod(bounded_docker.intercept)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = Target("sample", "default", self.root, "minimal-demo")
        self.policy = bounded_docker.policy(self.target, "attempt", self.root)
        self.node = {
            "id": NODE_ID,
            "name": "/sample-local-worker",
            "cluster": "sample-local",
            "role": "worker",
            "image": IMAGE,
            "memory": 8589934592,
            "swap": 8589934592,
            "cpu": 2000000000,
            "pids": 2048,
            "running": False,
            "restartCount": 0,
            "startedAt": "0001-01-01T00:00:00Z",
            "ports": {},
        }
        self.calls = []

    def invoke(self, command):
        self.calls.append(command[0])
        if command[0] == "create":
            return NODE_ID
        if command[0] == "inspect":
            self.assertEqual(command[-1], NODE_ID)
            self.assertIn(".HostConfig.PortBindings", command[2])
            return json.dumps(self.node)
        self.assertEqual(command, ["start", NODE_ID])
        (journal,) = bounded_docker.read_journals(self.root)
        self.assertEqual(journal["phase"], "prestart-verified")
        self.assertEqual(journal["beforeStart"], self.node)
        return NODE_ID

    def test_pinned_worker_proves_absence_of_listeners_before_start(self):
        self.assertEqual(self.create(RUN, self.policy, self.invoke).strip(), NODE_ID)
        self.assertEqual(self.calls, ["create", "inspect", "start"])

    def test_kind_api_publish_matches_docker_inspection(self):
        self.check_publish("control-plane", "39837", "6443")

    def test_kind_https_publish_matches_docker_inspection(self):
        self.check_publish("worker", "18443", "8443")

    def check_publish(self, role, host, port):
        # Recorded with kind v0.31.0 and a fake Docker executable on Linux.
        target = Target(
            "sample",
            "default",
            self.root,
            "minimal-demo",
            18443 if role == "worker" else None,
        )
        selection = bounded_docker.policy(target, "attempt", self.root)
        args = [arg.replace("worker", role) for arg in RUN[:-1]]
        name = f"{target.name}-{role}"
        mapping = f"--publish=127.0.0.1:{host}:{port}/TCP"
        extra = ["-e", "KUBECONFIG=/etc/kubernetes/admin.conf"] if role == "control-plane" else []
        for bad in (
            mapping.replace("TCP", "UDP"),
            mapping.replace("TCP", "Tcp"),
            mapping.replace("127.0.0.1", "0.0.0.0"),
            mapping.replace(host, "65536"),
        ):
            with self.assertRaisesRegex(ValueError, "adapter-protocol"):
                self.create([*args, bad, *extra, IMAGE], selection, self.invoke)
        self.assertEqual(self.calls, [])
        memory = selection["nodes"][name]["memoryBytes"]
        self.node.update(
            name="/" + name,
            role=role,
            memory=memory,
            swap=memory,
            ports={port + "/tcp": [{"HostIp": "127.0.0.1", "HostPort": host}]},
        )
        self.create([*args, mapping, *extra, IMAGE], selection, self.invoke)
        self.assertEqual(self.calls, ["create", "inspect", "start"])

    def test_version_change_stops_before_docker(self):
        with patch.object(
            runtime, "command", return_value="kind v0.32.0 go1.26 linux/amd64"
        ) as tool:
            with self.assertRaisesRegex(ValueError, "reviewed kind version"):
                runtime.prerequisites(self.target, creating=True)
        tool.assert_called_once_with(self.target, ["kind", "version"])

    def test_unknown_run_shape_precedes_claim_and_create(self):
        for args in (
            [],
            ["run", "--name", "other", IMAGE],
            RUN + ["sh"],
            [*RUN[:-1], "--rm", IMAGE],
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.create(args, self.policy, self.invoke)
        self.assertFalse(self.calls)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_wrong_identity_limits_or_listener_never_start(self):
        for field, value in (
            ("id", "d" * 64),
            ("name", "/wrong"),
            ("role", "control-plane"),
            ("cluster", "wrong"),
            ("running", 0),
            ("restartCount", False),
            ("image", IMAGE + "0"),
            ("pids", 2049),
            ("cpu", 1),
            ("memory", 1),
            ("swap", -1),
            ("ports", {"8443/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18443"}]}),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as tmp:
                self.calls.clear()
                policy = bounded_docker.policy(self.target, "attempt", Path(tmp))
                with patch.dict(self.node, {field: value}), self.assertRaises(ValueError):
                    self.create(RUN, policy, self.invoke)
                self.assertEqual(self.calls, ["create", "inspect"])
                (journal,) = bounded_docker.read_journals(Path(tmp))
                self.assertEqual((journal["id"], journal["phase"]), (NODE_ID, "created"))

    def test_unknown_policy_version_precedes_claim(self):
        with self.assertRaisesRegex(ValueError, "adapter-protocol"):
            self.create(RUN, self.policy | {"version": 2}, self.invoke)
        self.assertFalse(self.calls)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_journal_replacement_failure_prevents_start(self):
        with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            self.create(RUN, self.policy, self.invoke)
        self.assertEqual(self.calls, ["create", "inspect"])
        (journal,) = bounded_docker.read_journals(self.root)
        self.assertEqual(journal["phase"], "created")

    def test_partial_create_keeps_claim_and_blocks_retry(self):
        def partial(command):
            self.assertEqual(command[0], "create")
            return NODE_ID[:12]

        with self.assertRaisesRegex(ValueError, "immutable"):
            self.create(RUN, self.policy, partial)
        (claim,) = self.root.glob("*.claim")
        self.assertEqual(json.loads(claim.read_text())["phase"], "create-requested")
        with self.assertRaises(FileExistsError):
            self.create(RUN, self.policy, self.invoke)
        self.assertFalse(self.calls)

    def test_lost_start_response_does_not_authorize_another_start(self):
        def interrupted(command):
            result = self.invoke(command)
            if command[0] == "start":
                raise TimeoutError("private diagnostic")
            return result

        with self.assertRaisesRegex(ValueError, "docker-start"):
            self.create(RUN, self.policy, interrupted)
        (journal,) = bounded_docker.read_journals(self.root)
        self.assertEqual(journal["phase"], "prestart-verified")
        self.assertNotIn("startCompletedAt", journal)
        with self.assertRaises(FileExistsError):
            self.create(RUN, self.policy, self.invoke)
        self.assertEqual(self.calls, ["create", "inspect", "start"])
