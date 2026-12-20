"""Exercise the selected Linux adapter on private synthetic stores."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from src.k8s_infrastructure_provider import host_admission
from tests.fixtures.host_admission import request


class ObserverTests(unittest.TestCase):
    api = host_admission

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.value = request()
        self.live = self.api.compat.observation
        for item in self.value["disk"]:
            directory = self.root / item["id"]
            directory.mkdir()
            item["path"] = str(directory)
        self.enterContext(patch.object(self.live, "memory_observation", return_value={}))
        self.enterContext(patch.object(self.live, "mem_available", return_value=19 * 1024**3))
        self.mounts = self.enterContext(
            patch.object(self.live, "mount_records", return_value=[(self.root, "ext4")])
        )
        self.boot = self.enterContext(patch.object(self.live, "host_id", return_value="boot"))

    def test_one_mount_snapshot_and_one_free_space_sample_per_device(self):
        with patch("os.statvfs", wraps=os.statvfs) as sample:
            observed = self.api.observe(self.value, expected_host_id="boot")
        self.mounts.assert_called_once()
        sample.assert_called_once()
        self.assertEqual(len({entry["filesystemId"] for entry in observed["disk"].values()}), 1)
        self.assertNotIn(str(self.root), json.dumps(observed))

    def test_boot_change_during_scan_and_nested_mount_are_refused(self):
        self.boot.side_effect = ["boot", "new"]
        with self.assertRaises(self.api.Refusal) as error:
            self.api.observe(self.value, expected_host_id="boot")
        self.assertEqual(error.exception.code, "identity-mismatch")
        self.boot.side_effect = None
        self.mounts.return_value.append((self.root / "images" / "hidden", "ext4"))
        with self.assertRaisesRegex(self.api.Refusal, "Nested mount"):
            self.api.observe(self.value, expected_host_id="boot")

    def test_preview_avoids_even_boot_identity_and_disk_probe(self):
        path = self.root / "request.json"
        path.write_text(json.dumps(self.value))
        with (
            patch("subprocess.Popen", side_effect=AssertionError),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(self.api.main(["preview", "--request", str(path)]), 0)
        self.boot.assert_not_called()
        self.mounts.assert_not_called()
        receipt = json.loads(output.getvalue())
        self.assertNotIn("admitted", receipt)
        self.assertFalse(receipt["liveAdmission"])
        self.assertEqual(receipt["sourceDigest"], self.api.source_digest())


class LinuxTests(unittest.TestCase):
    api = host_admission

    def setUp(self):
        self.live = self.api.compat.observation
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "host space"
        self.root.mkdir()
        self.value = request()
        for item in self.value["disk"]:
            directory = self.root / item["id"]
            directory.mkdir()
            item["path"] = str(directory)
        self.scope = self.root / "tools"
        self.scope.mkdir()
        self.value["memory"][2]["cgroup"] = str(self.scope)
        for name, value in {
            "cpu.max": "100000 100000",
            "memory.max": str(2 * 1024**3),
            "memory.current": "1024",
            "memory.stat": "anon 1024\nfile 0",
        }.items():
            (self.scope / name).write_text(value)
        mount = str(self.root).replace(" ", r"\040")
        self.proc = {
            "/proc/sys/kernel/random/boot_id": "test-boot\n",
            "/proc/self/cgroup": "1:cpu:/old\n0::/tools\n",
            "/proc/meminfo": "MemTotal: 25000000 kB\nMemAvailable: 19922944 kB\n",
            "/proc/self/mountinfo": f"10 1 8:2 / {mount} rw - ext4 /dev/mock rw\n",
        }
        read = Path.read_text

        def read_text(path, *args, **kwargs):
            if path.is_relative_to("/proc"):
                return self.proc[str(path)]
            return read(path, *args, **kwargs)

        self.enterContext(patch.object(Path, "read_text", read_text))
        self.enterContext(patch.object(self.live, "CGROUP_ROOT", self.root))
        self.system = self.enterContext(patch("platform.system", return_value="Linux"))
        stats = self.enterContext(patch("os.statvfs")).return_value
        stats.f_bavail, stats.f_frsize = 45, 1024**3
        self.boot = self.api.host_id()

    def test_explicit_observation_credits_only_resident_anon(self):
        self.assertEqual(self.live.mount_points(), [self.root])
        path = self.root / "request.json"
        path.write_text(json.dumps(self.value))
        args = ["observe", "--execute", "--request", str(path), "--host-id", self.boot]
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(self.api.main(args), 0)
        receipt = json.loads(output.getvalue())
        self.assertTrue(receipt["liveAdmission"])
        self.assertFalse(receipt["installedAcceptance"])
        self.assertEqual(receipt["memoryRemainingBytes"], 4 * 1024**3 + 1024)
        self.assertNotIn(str(self.root), output.getvalue())

    def test_native_prerequisites_and_evidence_are_required(self):
        self.system.return_value = "Darwin"
        with self.assertRaisesRegex(self.api.Refusal, "Linux"):
            self.api.host_id()
        self.system.return_value = "Linux"
        with self.assertRaisesRegex(self.api.Refusal, "identity"):
            self.api.observe(self.value, expected_host_id="old-boot")
        for path, replacement, message in (
            ("/proc/self/cgroup", "1:cpu:/legacy", "cgroup v2"),
            ("/proc/meminfo", "MemTotal: 42 kB", "MemAvailable"),
            ("/proc/self/mountinfo", "bad-record", "Malformed host metric"),
        ):
            with self.subTest(path=path), patch.dict(self.proc, {path: replacement}):
                with self.assertRaisesRegex(self.api.Refusal, message):
                    self.api.observe(self.value, expected_host_id=self.boot)

    def test_unbounded_overlapping_or_inconsistent_accounts_are_refused(self):
        for file, value, message in (
            ("memory.stat", "file 1024", "anonymous"),
            ("memory.stat", "anon 2048", "Inconsistent"),
            ("memory.max", str(3 * 1024**3), "memory exceeds"),
            ("cpu.max", "200000 100000", "CPU exceeds"),
        ):
            path = self.scope / file
            original = path.read_bytes()
            path.write_text(value)
            with self.subTest(file=file), self.assertRaisesRegex(self.api.Refusal, message):
                self.api.observe(self.value, expected_host_id=self.boot)
            path.write_bytes(original)
        with patch.dict(self.value["memory"][0], cgroup=str(self.scope)):
            with self.assertRaisesRegex(self.api.Refusal, "Overlapping"):
                self.api.observe(self.value, expected_host_id=self.boot)
        with patch.dict(self.value["disk"][0], path=str(self.root)):
            with self.assertRaisesRegex(self.api.Refusal, "Overlapping disk"):
                self.api.observe(self.value, expected_host_id=self.boot)
        del self.value["memory"][2]["cgroup"]
        with self.assertRaisesRegex(self.api.Refusal, "enforced"):
            self.api.observe(self.value, expected_host_id=self.boot)
