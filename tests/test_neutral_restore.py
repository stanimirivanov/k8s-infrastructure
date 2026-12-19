"""Replay the neutral restore's file operations without a daemon or cluster."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

REHEARSAL = Path(__file__).resolve().parents[1] / "clusters/local-kind/iac-pilot/rehearsal"
RESTORE = REHEARSAL / "restore"
LIMIT = 8 * 1024**2


class RestoreFixtureTests(unittest.TestCase):
    def test_only_the_exporter_mounts_the_original_claim(self):
        _, _, source, job = yaml.safe_load_all((REHEARSAL / "probes.yaml").read_text())
        original = job["spec"]["template"]["spec"]
        image = original["containers"][0]["image"]
        self.assertRegex(image, r"busybox:1\.37\.0-glibc@sha256:[a-f0-9]{64}$")
        self.assertEqual(
            original["initContainers"][0]["command"], ["cp", "/bin/busybox", "/data/probe"]
        )
        self.assertEqual(original["initContainers"][0]["image"], image)
        self.assertEqual(source["metadata"]["name"], "probe-data")
        self.assertEqual(source["spec"]["resources"]["requests"]["storage"], "16Mi")
        claim = yaml.safe_load((RESTORE / "claim.yaml").read_text())
        self.assertEqual(claim["kind"], "PersistentVolumeClaim")
        self.assertEqual(claim["spec"], source["spec"])
        self.assertEqual(claim["metadata"], {"name": "restore-data", "namespace": "kind-rehearsal"})
        for name, volume, readonly in (
            ("export", "probe-data", True),
            ("import", "restore-data", False),
            ("verify", "restore-data", True),
        ):
            with self.subTest(name=name):
                doc = yaml.safe_load((RESTORE / f"{name}.yaml").read_text())
                self.assertEqual(
                    doc["metadata"], {"name": f"probe-{name}", "namespace": "kind-rehearsal"}
                )
                spec = doc["spec"]
                if name == "verify":
                    self.assertEqual(doc["kind"], "Job")
                    self.assertEqual(spec["backoffLimit"], 0)
                    self.assertEqual(spec["activeDeadlineSeconds"], 120)
                    self.assertNotIn("ttlSecondsAfterFinished", spec)
                    spec = spec["template"]["spec"]
                else:
                    self.assertEqual(doc["kind"], "Pod")
                    self.assertEqual(spec["activeDeadlineSeconds"], 300)
                self.assertFalse(spec["automountServiceAccountToken"])
                self.assertEqual(spec["restartPolicy"], "Never")
                self.assertNotIn("initContainers", spec)
                (container,) = spec["containers"]
                self.assertEqual(container["image"], image)
                self.assertEqual(
                    container["command"],
                    ["cmp", "/bin/busybox", "/data/probe"]
                    if name == "verify"
                    else ["sleep", "270"],
                )
                self.assertEqual(
                    spec["volumes"],
                    [
                        {
                            "name": "data",
                            "persistentVolumeClaim": {"claimName": volume, "readOnly": readonly},
                        }
                    ],
                )
                self.assertEqual(
                    container["volumeMounts"],
                    [{"name": "data", "mountPath": "/data", "readOnly": readonly}],
                )
                self.assertEqual(
                    container["resources"]["limits"], {"cpu": "100m", "memory": "32Mi"}
                )
                self.assertTrue(spec["securityContext"]["runAsNonRoot"])
                self.assertFalse(container["securityContext"]["allowPrivilegeEscalation"])
                if name != "verify":
                    self.assertEqual(container["workingDir"], "/data")


class NativeCopyTests(unittest.TestCase):
    """Run the operator's native commands with ordinary directories standing in for mounts."""

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = root / "probe-data"
        self.copy = root / "outside"
        self.fresh = root / "restore-data"
        for directory in (self.source, self.copy, self.fresh):
            directory.mkdir(mode=0o700)
        self.reference = root / "reference"
        self.reference.write_bytes(bytes(range(256)) * 513)
        (self.source / "probe").write_bytes(self.reference.read_bytes())

    def command(self, *args, cwd=None, data=None):
        return subprocess.run(
            args, cwd=cwd or self.copy, input=data, capture_output=True, timeout=10, check=False
        )

    def export(self):
        checksum = self.command("sha256sum", "probe", cwd=self.source)
        self.assertEqual(checksum.returncode, 0)
        self.assertRegex(checksum.stdout, rb"^[a-f0-9]{64}  probe\n$")
        self.assertEqual(self.copy.stat().st_mode & 0o777, 0o700)
        stream = self.command("head", "-c", "8388609", "probe", cwd=self.source)
        self.assertEqual(stream.returncode, 0)
        for name, data in (("probe", stream.stdout), ("source.sha256", checksum.stdout)):
            path = self.copy / name
            with os.fdopen(
                os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as output:
                output.write(data)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        return self.copy / "probe"

    def test_restore_succeeds_after_source_loss_and_detects_destination_damage(self):
        backup = self.export()
        (self.source / "probe").unlink()
        self.assertEqual(
            self.command("sha256sum", "--check", "--strict", "source.sha256").returncode, 0
        )
        self.assertEqual(
            self.command(
                "dd", "of=probe", "bs=65536", "conv=fsync", cwd=self.fresh, data=backup.read_bytes()
            ).returncode,
            0,
        )
        restored = self.fresh / "probe"
        self.assertFalse(backup.samefile(restored))
        self.assertEqual(self.command("cmp", self.reference, restored).returncode, 0)
        restored.write_bytes(b"partial")
        self.assertEqual(self.command("cmp", self.reference, restored).returncode, 1)
        self.assertEqual(backup.read_bytes(), self.reference.read_bytes())
        self.assertTrue(restored.exists())
        restored.unlink()
        self.assertTrue(backup.exists())

    def test_missing_and_corrupt_exports_signal_failure_without_writing_a_claim(self):
        backup = self.export()
        backup.write_bytes(b"corrupt")
        for missing in (False, True):
            if missing:
                backup.unlink()
            result = self.command("sha256sum", "--check", "--strict", "source.sha256")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"FAILED", result.stdout)
            self.assertTrue((self.copy / "source.sha256").is_file())
            self.assertEqual(backup.exists(), not missing)
            self.assertEqual(list(self.fresh.iterdir()), [])

    def test_stream_and_disk_bounds_and_timeout(self):
        for size in (0, LIMIT - 1, LIMIT, LIMIT + 1, LIMIT + 2):
            with self.subTest(size=size):
                with (self.source / "probe").open("wb") as stream:
                    stream.truncate(size)
                backup = self.export()
                observed = backup.stat().st_size
                self.assertEqual(observed, min(size, LIMIT + 1))
                self.assertEqual(self.command("test", "-s", "probe").returncode == 0, size > 0)
                self.assertEqual(
                    self.command("test", str(observed), "-le", "8388608").returncode == 0,
                    size <= LIMIT,
                )
                backup.unlink()
                (self.copy / "source.sha256").unlink()
        for free in (33554431, 33554432, 33554433):
            self.assertEqual(
                self.command("test", str(free), "-ge", "33554432").returncode == 0,
                free >= 32 * 1024**2,
            )
        backup = self.export()
        with self.assertRaises(FileExistsError):
            self.export()
        self.assertTrue(backup.exists())
        self.assertEqual(self.command("timeout", "0.1s", "sleep", "10").returncode, 124)
        self.assertTrue((self.copy / "source.sha256").exists())
