"""Filesystem contract and binding checks without a live cluster."""

import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


class FilesystemProbeTests(unittest.TestCase):
    def test_competing_writer_fails_then_replacement_reads_durable_state(self):
        from scripts.minimal_delegation_storage_worker import exercise
        from scripts.providers.local_kind.minimal_demo.delegation import storage
        from scripts.providers.local_kind.profile import Target

        class CapturedPod(BaseException):
            """Stop the fixture after the writer Pod has been rendered."""

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            target = Target("qual-storage", "default", root, "minimal-demo")
            with (
                patch.object(storage.secrets, "token_hex", return_value="neutral"),
                patch.object(storage, "_create", side_effect=("claim", CapturedPod)) as create,
                self.assertRaises(CapturedPod),
            ):
                storage.qualify_storage(target, target.consumer + "-apps")
            pod = create.call_args.args[1]
            command = pod["spec"]["containers"][0]["command"]
            self.assertEqual(command[:4], ["python", "-I", "-B", "-c"])
            self.assertEqual(command[5:], ["writer", "neutral"])

            writer = subprocess.Popen(
                [
                    sys.executable,
                    *command[1:4],
                    (
                        "from pathlib import Path; import sys; "
                        "worker = {'__name__': 'fixture_worker'}; "
                        "exec(compile(sys.argv[1], '<embedded>', 'exec'), worker); "
                        "worker['exercise'](Path(sys.argv[2]), *sys.argv[3:])"
                    ),
                    command[4],
                    name,
                    *command[5:],
                ],
                cwd=root,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            try:
                deadline = time.monotonic() + 10
                while not (root / "qualification" / "ready").is_file():
                    if writer.poll() is not None or time.monotonic() >= deadline:
                        self.fail("Neutral writer did not acquire both locks")
                    time.sleep(0.02)
                exercise(root, "contender", "neutral")
                exercise(root, "release", "neutral")
                self.assertEqual(writer.wait(timeout=10), 0)
                exercise(root, "replacement", "neutral")
                with self.assertRaisesRegex(ValueError, "persisted"):
                    exercise(root, "replacement", "wrong")
            finally:
                if writer.poll() is None:
                    writer.kill()
                writer.communicate(timeout=10)

    def test_foreign_worker_affinity_cannot_qualify_retained_binding(self):
        from scripts.providers.local_kind.minimal_demo.delegation.storage import validate_binding

        pod = {"metadata": {"uid": "writer"}, "spec": {"nodeName": "qual-demo-local-worker"}}
        claim = {
            "metadata": {"name": "probe", "namespace": "qual-demo-apps", "uid": "claim"},
            "spec": {
                "volumeName": "new-pv",
                "storageClassName": "local-retained",
                "accessModes": ["ReadWriteOnce"],
            },
            "status": {"phase": "Bound"},
        }
        volume = {
            "metadata": {"name": "new-pv", "uid": "volume"},
            "spec": {
                "storageClassName": "local-retained",
                "persistentVolumeReclaimPolicy": "Retain",
                "accessModes": ["ReadWriteOnce"],
                "hostPath": {"path": "/var/local-path-provisioner/fixture"},
                "capacity": {"storage": "1Gi"},
                "claimRef": {"namespace": "qual-demo-apps", "name": "probe", "uid": "claim"},
                "nodeAffinity": {
                    "required": {
                        "nodeSelectorTerms": [
                            {
                                "matchExpressions": [
                                    {
                                        "key": "kubernetes.io/hostname",
                                        "operator": "In",
                                        "values": ["foreign-worker"],
                                    }
                                ]
                            }
                        ]
                    }
                },
            },
            "status": {"phase": "Bound"},
        }
        with self.assertRaisesRegex(ValueError, "Retain identity or worker placement"):
            validate_binding(claim, volume, pod, "claim", "qual-demo-local-worker")
        expression = volume["spec"]["nodeAffinity"]["required"]["nodeSelectorTerms"][0][
            "matchExpressions"
        ][0]
        expression["values"] = ["qual-demo-local-worker"]
        self.assertEqual(
            validate_binding(claim, volume, pod, "claim", "qual-demo-local-worker")["volumeUID"],
            "volume",
        )
