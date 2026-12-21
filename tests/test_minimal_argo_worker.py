"""Exercise the isolated child against a real Git archive and hostile ambient paths."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import consumer_capacity, minimal_argo, minimal_bootstrap
from scripts.capabilities.host_admission.policy import digest
from scripts.providers.local_kind.minimal_demo.argo import cycle
from src.k8s_infrastructure_qualification.argo_cycle import _child as _cycle_child
from src.k8s_infrastructure_qualification.argo_cycle import _measure as measure
from src.k8s_infrastructure_qualification.argo_cycle import _process as process
from src.k8s_infrastructure_qualification.argo_cycle import _window as window


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.home / "provider"
        self.source.mkdir()
        self.inputs = cycle.main.__self__
        self.enterContext(
            patch.dict(
                os.environ,
                {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
                | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
                clear=True,
            )
        )

    def git(self, *args):
        return (
            subprocess.check_output(["git", "-C", str(self.source), *args], timeout=10)
            .decode()
            .strip()
        )

    def commit(self):
        self.git("init", "--quiet", "--template=", "--object-format=sha1")
        self.git("add", ".")
        self.git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "fixture",
        )
        return {
            "providerRevision": self.git("rev-parse", "HEAD"),
            "artifactDigest": "selected",
        }

    def artifact(self):
        return subprocess.check_output(
            [
                sys.executable,
                "-E",
                "-s",
                "-B",
                "-m",
                "scripts.minimal_bootstrap",
                "source-digest",
            ],
            cwd=self.source,
            timeout=10,
            text=True,
        ).strip()

    def test_selected_archive_isolated_from_unrelated_checkout_and_wrong_artifact(self):
        root = minimal_bootstrap.ROOT
        for path in ("scripts", "src", "clusters/local-kind"):
            shutil.copytree(
                root / path,
                self.source / path,
                ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", ".*cache*"),
            )
        shutil.copyfile(root / "uv.lock", self.source / "uv.lock")
        selection = self.commit()
        selection["artifactDigest"] = self.artifact()
        marker = self.home / "ambient"
        (self.home / "sitecustomize.py").write_text(f"open({str(marker)!r},'w').close()\n")
        (self.home / "unrelated_checkout.py").write_text(
            "raise RuntimeError('unrelated checkout')\n"
        )
        with (
            patch.dict(os.environ, PYTHONPATH=str(self.home)),
            process.reviewed_source(self.inputs, self.source, selection, self.home) as staged,
        ):
            self.assertNotEqual(staged, self.source)
            worker = process.Worker(staged, "different", self.inputs)
            with process.launch(worker, "minimal_argo", ["status"], 10) as child:
                self.assertEqual(
                    self.result(child), (1, {"failure": {"category": "identity-mismatch"}})
                )
        self.assertFalse(marker.exists())
        self.assertFalse(staged.exists())

    def result(self, child):
        while (result := child.poll()) is None:
            time.sleep(0.01)
        return result

    def fake(self, body):
        scripts = self.source / "scripts"
        scripts.mkdir()
        (scripts / "__init__.py").touch()
        (scripts / "minimal_bootstrap.py").write_text("def source_digest(): return 'selected'\n")
        (scripts / "resource_peaks.py").write_text(body)
        return process.Worker(self.source, "selected", self.inputs)

    def test_child_cannot_resolve_ambient_import_and_preserves_nonzero_exit(self):
        (self.home / "unrelated_checkout.py").touch()
        worker = self.fake("""import importlib.util
def main(argv):
    if importlib.util.find_spec("unrelated_checkout") is not None:
        return 0
    print('{"failure":{"category":"cancelled"}}')
    return 17
""")
        profile = Path("clusters/local-kind/minimal-demo/profile.yaml")
        (self.source / profile).parent.mkdir(parents=True)
        shutil.copyfile(minimal_bootstrap.ROOT / profile, self.source / profile)
        lock = self.source / "uv.lock"
        lock.write_text("changed")
        with (
            self.assertRaisesRegex(ValueError, "dependency locks differ"),
            process.reviewed_source(self.inputs, self.source, self.commit(), self.home),
        ):
            self.fail("unexpected worker")
        shutil.copyfile(minimal_bootstrap.ROOT / "uv.lock", lock)
        selection = self.commit()
        with (
            patch.dict(os.environ, PYTHONPATH=str(self.home)),
            process.reviewed_source(self.inputs, self.source, selection, self.home) as staged,
            process.launch(
                process.Worker(staged, worker.artifact, self.inputs), "resource_peaks", [], 5
            ) as child,
        ):
            self.assertEqual(self.result(child), (17, {"failure": {"category": "cancelled"}}))

    def test_deadline_reaps_the_owned_worker(self):
        worker = self.fake("import time\ndef main(argv): time.sleep(60)\n")
        with (
            self.assertRaises(TimeoutError),
            process.launch(worker, "resource_peaks", [], 1) as child,
        ):
            self.result(child)
        self.assertIsNotNone(child.process.poll())

    def test_output_through_limit_is_accepted(self):
        worker = self.fake("""def main(argv):
    print('{}'+' '*(int(argv[0])-3))
    return 0
""")
        for size in (process.OUTPUT_BYTES - 1, process.OUTPUT_BYTES):
            with process.launch(worker, "resource_peaks", [str(size)], 5) as child:
                self.assertEqual(self.result(child), (0, {}))
                self.assertEqual(len(child.output), size)

    def test_output_larger_than_limit_is_refused(self):
        worker = self.fake(f"def main(argv): print('x'*{process.OUTPUT_BYTES});return 0\n")
        with (
            self.assertRaisesRegex(ValueError, "output bound"),
            process.launch(worker, "resource_peaks", [], 5) as child,
        ):
            self.result(child)

    def test_approval_reads_only_the_requested_action_and_digest(self):
        from contextlib import redirect_stderr
        from io import StringIO

        prompt = {"action": "suspend", "approvalDigest": "proof"}
        for reply, timeout, expected in [
            (b"suspend proof\n", 1, None),
            (b"no\n", 1, ValueError),
            (b"", 1, ValueError),
            (b"too long to match\n", 1, ValueError),
            (b"", 0, TimeoutError),
        ]:
            reader, writer = os.pipe()
            with os.fdopen(reader, "rb") as stream, redirect_stderr(StringIO()):
                with os.fdopen(writer, "wb") as output:
                    output.write(reply)
                if expected:
                    with self.assertRaises(expected):
                        measure.approve(self.inputs, stream.fileno(), prompt, timeout, lambda: None)
                else:
                    measure.approve(self.inputs, stream.fileno(), prompt, timeout, lambda: None)

    def test_refuses_symlinks_and_excess_entries_before_extraction(self):
        (self.source / "link").symlink_to("missing")
        selection = self.commit()
        with (
            self.assertRaisesRegex(ValueError, "ordinary files"),
            process.reviewed_source(self.inputs, self.source, selection, self.home),
        ):
            self.fail("unexpected source")
        (self.source / "link").unlink()
        for n in range(process.SOURCE_ENTRIES + 1):
            (self.source / str(n)).touch()
        selection["providerRevision"] = self.commit()["providerRevision"]
        with (
            self.assertRaisesRegex(ValueError, "size bound"),
            process.reviewed_source(self.inputs, self.source, selection, self.home),
        ):
            self.fail("unexpected source")

    def test_child_checks_the_selected_package_and_artifact_before_dispatch(self):
        with (
            contextlib.chdir(self.source),
            patch.object(sys, "path", list(sys.path)),
            patch.object(
                sys, "argv", ["child", "lib", "lib", "minimal_bootstrap", "selected", "{}"]
            ),
            patch.object(minimal_bootstrap, "source_digest", return_value="selected"),
        ):
            with self.assertRaisesRegex(ValueError, "Missing selected"):
                _cycle_child.main()
            self.fake("")
            self.assertEqual(_cycle_child.main(), 0)
            sys.argv[4] = "wrong"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(_cycle_child.main(), 1)

    def test_refuses_missing_output_pipe(self):
        with self.assertRaisesRegex(ValueError, "output pipe"):
            process.Child(Mock(stdout=None), 5)

    def test_bad_output_is_withheld_and_status_preserved(self):
        worker = self.fake("def main(argv): print('private detail');return 3\n")
        with process.launch(worker, "resource_peaks", [], 5) as child:
            result = self.result(child)
        self.assertEqual(result, (3, {}))
        with self.assertRaises(cycle.failure.Failure) as failure:
            process.check_result(self.inputs, result, "resume")
        self.assertEqual(
            failure.exception.evidence,
            {"category": "native-operation-failed", "phase": "resume", "exitCode": 3},
        )


class NativeCycleProcessTests(unittest.TestCase):
    def test_reads_final_json_written_as_the_native_process_exits(self):
        reader, writer = os.pipe()

        def exit_with_result():
            with os.fdopen(writer, "wb") as stream:
                stream.write(b'{"state":"observed"}')
            return 0

        with os.fdopen(reader, "rb") as stdout:
            native = Mock(spec=subprocess.Popen, stdout=stdout, poll=exit_with_result)
            result = process.Child(native, 5).poll()

        self.assertEqual(result, (0, {"state": "observed"}))

    def test_suspend_refuses_active_applications_under_the_native_lifecycle_lock(self):
        for changed, message in (
            ("lifecycle", "Lifecycle receipt"),
            ("nodes", "Node identity"),
            ("applications", "Active Applications"),
        ):
            with self.subTest(changed=changed):
                self.guarded_suspend(changed, message)

    def guarded_suspend(self, changed, message):
        target = Mock(spec=cycle.Target)
        delegation = Mock(spec=cycle.cli.delegated_argo_config.Delegation)
        lifecycle = {"phase": "running"}
        guard = {"lifecycleDigest": digest(lifecycle), "nodeUids": {"worker": "uid"}}
        if changed == "lifecycle":
            guard["lifecycleDigest"] = "stale"
        if changed == "nodes":
            guard["nodeUids"] = {}
        argv = ["child", "site", "site", "minimal_argo", "artifact", json.dumps(guard), "suspend"]

        def operate(*args, **kwargs):
            minimal_argo.load_receipt(Path("lifecycle.json"), {})
            self.fail("Native suspend proceeded with active Applications")

        def main(args):
            minimal_argo.operate(target, delegation, args[0], 10)
            return 0

        with (
            contextlib.chdir(minimal_bootstrap.ROOT),
            patch.object(sys, "argv", argv),
            patch.object(sys, "path", list(sys.path)),
            patch.object(minimal_bootstrap, "source_digest", return_value="artifact"),
            patch.object(minimal_argo, "main", side_effect=main),
            patch.object(minimal_argo, "operate", side_effect=operate),
            patch.object(minimal_argo, "load_receipt", return_value=lifecycle),
            patch.object(minimal_argo, "terminal_workflows"),
            patch.object(
                minimal_argo, "reviewed_applications", side_effect=ValueError("Active Applications")
            ),
            patch.object(
                consumer_capacity,
                "observations",
                return_value={"worker": {"metadata": {"name": "worker", "uid": "uid"}}},
            ),
            self.assertRaisesRegex(ValueError, message),
        ):
            _cycle_child.main()


class PeakReceiptTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "receipt"
        spec = window.WindowSpec(10, 2, 10**9, 1024, ValueError, ValueError)
        self.receipt = window.Window(
            spec, self.path, self.enterContext(contextlib.ExitStack()), {}, {}
        )
        self.start = {
            "record": "start",
            "collectionId": "40000000-0000-0000-0000-000000000001",
            "createdAtUnixNs": 1,
        }

    def write(self, data):
        self.path.write_bytes(data)
        self.path.chmod(0o600)

    def test_waits_for_complete_lines_and_detects_rewritten_bytes(self):
        self.receipt.refresh()
        raw = json.dumps(self.start).encode()
        self.write(raw)
        self.receipt.refresh()
        with self.assertRaisesRegex(ValueError, "partial record"):
            self.receipt.final_digest()
        self.write(raw + b"\n")
        self.receipt.refresh()
        self.write(raw.replace(b"start", b"other") + b"\n")
        with self.assertRaisesRegex(ValueError, "changed during"):
            self.receipt.final_digest()

    def test_no_sample_times_or_digest_without_a_receipt(self):
        for operation in (
            self.receipt.opening,
            self.receipt.receipt_info,
            self.receipt.final_digest,
            lambda: self.receipt.closing(0),
        ):
            with self.assertRaises(ValueError):
                operation()

    def test_rejects_malformed_and_out_of_sequence_records(self):
        self.write(b"[]\n")
        with self.assertRaisesRegex(ValueError, "Invalid collector"):
            self.receipt.refresh()
        for bad in ({}, self.start | {"record": "result"}):
            with self.assertRaises(ValueError):
                self.receipt.append(bad)
        self.receipt.append(self.start)
        with self.assertRaisesRegex(ValueError, "window differs"):
            self.receipt.append(self.start | {"record": "window"})

    def test_final_receipt_cannot_be_truncated_rewritten_or_removed(self):
        self.write(json.dumps(self.start).encode() + b"\n")
        self.receipt.refresh()
        with (
            patch.object(os, "pread", return_value=b""),
            self.assertRaisesRegex(ValueError, "shrank"),
        ):
            self.receipt.final_digest()
        self.receipt.final_digest()
        with self.path.open("ab") as stream:
            stream.write(b" ")
        with self.assertRaisesRegex(ValueError, "changed after"):
            self.receipt.verify_final()
        self.path.unlink()
        with self.assertRaisesRegex(ValueError, "disappeared"):
            self.receipt.refresh()
