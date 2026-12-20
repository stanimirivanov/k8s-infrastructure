"""Public cold-host preparation and pinned bootstrap handoff."""

import contextlib
import io
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from scripts import minimal_bootstrap
from scripts.capabilities.host_admission import observation as host
from scripts.capabilities.host_admission import policy as admission
from scripts.providers.local_kind import runtime
from scripts.providers.local_kind.minimal_demo import bootstrap, preparation
from scripts.providers.local_kind.profile import load_profile
from tests.fixtures.host_admission import GIB, request

ARTIFACT = "sha256:" + "a" * 64
BOOT = "sha256:" + "b" * 64
SCOPE = "sha256:" + "c" * 64
ENDPOINT = "unix:///var/run/docker.sock"
ENGINE = "reviewed-engine-id"


class PreparationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.attempts = self.root / "demo attempts"
        self.attempts.mkdir(mode=0o700)
        self.checkout = self.root / "reviewed provider"
        scripts = self.checkout / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "__init__.py").touch()
        (scripts / "minimal_bootstrap.py").write_text(
            "import sys\nassert sys.flags.no_site\n"
            "try:\n    from . import ignored_local\nexcept ImportError:\n    pass\n"
            f"assert sys.argv[1:] == ['source-digest']\nprint({ARTIFACT!r})\n"
        )
        profile = Path("clusters/local-kind/minimal-demo/profile.yaml")
        (self.checkout / profile).parent.mkdir(parents=True)
        shutil.copyfile(Path(__file__).resolve().parents[1] / profile, self.checkout / profile)
        (self.checkout / ".gitignore").write_text("/scripts/ignored_local.py\n")
        self.git("init", "--quiet", "--template=")
        self.git("add", ".")
        self.git("commit", "-qm", "Reviewed bootstrap")
        self.selection_file = self.root / "selection.json"
        value = request()
        value["memory"][2]["cgroup"] = "/sys/fs/cgroup/preparation.scope"
        self.selection: dict[str, Any] = {
            "version": 1,
            "providerRevision": self.git("rev-parse", "HEAD"),
            "artifactDigest": ARTIFACT,
            "consumer": "qual-demo",
            "dockerContext": "default",
            "dockerEndpoint": ENDPOINT,
            "dockerEngineId": ENGINE,
            "loopbackHttpsPort": 18443,
            "hostId": BOOT,
            "toolingCgroupIds": {"tools": SCOPE},
            "diskPhysicalIds": {item["id"]: SCOPE for item in value["disk"]},
            "attemptsRoot": str(self.attempts),
            "memory": value["memory"],
            "disk": value["disk"],
        }

    def git(self, *args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                str(self.checkout),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "-c",
                "commit.gpgSign=false",
                "-c",
                f"core.hooksPath={os.devnull}",
                *args,
            ],
            env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull},
            text=True,
            timeout=10,
        ).strip()

    def prepare(self, *args):
        self.selection_file.write_text(json.dumps(self.selection))
        self.selection_file.chmod(0o600)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = minimal_bootstrap.main(
                [
                    "prepare",
                    "--selection",
                    str(self.selection_file),
                    "--provider-checkout",
                    str(self.checkout),
                    *args,
                ]
            )
        return code, json.loads(output.getvalue())

    def test_preview_uses_the_reviewed_checkout_and_leaves_attempts_untouched(self):
        self.selection["artifactDigest"] = BOOT
        (self.checkout / "scripts" / "ignored_local.py").write_text(
            "raise RuntimeError('preview ran provider Python')\n"
        )
        with (
            patch.dict(os.environ, {"PYTHONPATH": str(Path.cwd())}),
            patch.object(runtime, "run", side_effect=AssertionError("provider access")),
            patch.object(host, "host_id", side_effect=AssertionError("live host observation")),
        ):
            code, result = self.prepare()
        self.assertEqual(code, 0)
        self.assertEqual(result["target"], "qual-demo-local")
        self.assertEqual(result["context"], "kind-qual-demo-local")
        self.assertEqual(result["loopbackHttpsPort"], 18443)
        self.assertEqual(result["artifactDigest"], BOOT)
        self.assertEqual(result["providerRevision"], self.selection["providerRevision"])
        self.assertFalse(result["artifactVerified"])
        self.assertFalse(result["liveAdmission"])
        self.assertEqual(list(self.attempts.iterdir()), [])
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all"), "")

    def mock_host(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.docker_root = self.root / "docker"
        self.docker_root.mkdir()
        cgroups = self.root / "cgroups"
        self.scope = cgroups / "preparation.scope"
        self.scope.mkdir(parents=True)
        for name, value in {
            "cpu.max": "100000 100000",
            "memory.max": str(2 * GIB),
            "memory.current": "0",
            "memory.stat": "anon 0",
        }.items():
            (self.scope / name).write_text(value)
        self.selection["memory"][2]["cgroup"] = str(self.scope)
        self.selection["toolingCgroupIds"]["tools"] = admission.digest(
            [self.scope.stat().st_dev, self.scope.stat().st_ino]
        )
        for item in self.selection["disk"]:
            path = self.root / item["id"]
            path.mkdir()
            item["path"] = str(path)
            info = path.stat()
            self.selection["diskPhysicalIds"][item["id"]] = admission.digest(
                [BOOT, info.st_dev, info.st_ino]
            )
        self.mounts = [(self.root, "ext4")]
        self.engine_endpoint = ENDPOINT
        self.engine_id = ENGINE
        self.kind_version = "v0.31.0"
        self.kubectl_version = "v1.35.0"
        self.free_bytes = 45 * GIB
        self.boot = BOOT
        self.memory = 19 * GIB
        self.command = stack.enter_context(patch.object(runtime, "run", side_effect=self.provider))
        stack.enter_context(patch.object(bootstrap.compat.bootstrap, "peer", return_value=2))
        stack.enter_context(
            patch.object(bootstrap.compat.bootstrap, "native_process", return_value=["dockerd"])
        )
        stack.enter_context(patch.object(host, "host_id", side_effect=lambda: self.boot))
        stack.enter_context(patch.object(host, "CGROUP_ROOT", cgroups))
        stack.enter_context(patch.object(host, "collector_cgroup", return_value=self.scope))
        stack.enter_context(patch.object(host, "mem_available", side_effect=lambda: self.memory))
        stack.enter_context(patch.object(host, "mount_records", side_effect=lambda: self.mounts))
        stack.enter_context(
            patch.object(
                host, "allocated_disk_bytes", side_effect=lambda paths: dict.fromkeys(paths, 0)
            )
        )
        stack.enter_context(
            patch.object(
                os,
                "statvfs",
                side_effect=lambda path: SimpleNamespace(f_bavail=self.free_bytes, f_frsize=1),
            )
        )
        self.listener = stack.enter_context(patch.object(bootstrap.socket, "socket"))

    def provider(self, args, **kwargs):
        self.assertEqual(kwargs["docker_context"], "default")
        self.assertGreater(kwargs["timeout"], 0)
        if args == ["kind", "version"]:
            return f"kind {self.kind_version} go1.25 linux/amd64"
        if args == ["kind", "get", "clusters"]:
            return ""
        if args == ["kubectl", "version", "--client", "-o", "json"]:
            return json.dumps({"clientVersion": {"gitVersion": self.kubectl_version}})
        if args[:4] == ["docker", "context", "inspect", "default"]:
            return json.dumps(self.engine_endpoint)
        if args[:3] != ["docker", "--context", "default"]:
            raise AssertionError(f"Unexpected provider command: {args}")
        if args[3:5] == ["version", "--format"]:
            return json.dumps({"client": "29.0.0", "server": "29.0.0"})
        if args[3:5] == ["info", "--format"]:
            if args[5] == "{{json .ID}}":
                return json.dumps(self.engine_id)
            return json.dumps(
                {
                    "os": "linux",
                    "architecture": "amd64",
                    "cpus": 4,
                    "memory": 14 * GIB,
                    "Driver": "overlay2",
                    "CgroupVersion": "2",
                    "CgroupDriver": "systemd",
                    "MemoryLimit": True,
                    "SwapLimit": True,
                    "CpuCfsQuota": True,
                    "PidsLimit": True,
                    "DockerRootDir": str(self.docker_root),
                }
            )
        if args[3:5] == ["image", "inspect"]:
            image = load_profile(name="minimal-demo")["nodeImage"]
            self.assertEqual(args[-1], image)
            return json.dumps(
                {
                    "digests": ["kindest/node@" + image.split("@")[1]],
                    "os": "linux",
                    "architecture": "amd64",
                }
            )
        if args[3:] == ["network", "inspect", "kind"]:
            return "[]"
        raise AssertionError(f"Unexpected provider command: {args}")

    def test_explicit_preparation_writes_an_admitted_private_attempt_for_pinned_bootstrap(self):
        self.mock_host()
        (self.checkout / "scripts" / "ignored_local.py").write_text(
            "raise RuntimeError('unreviewed module was imported')\n"
        )
        code, result = self.prepare("--execute")

        self.assertEqual(code, 0)
        self.assertTrue(result["liveAdmission"])
        self.assertTrue(result["artifactVerified"])
        self.assertTrue(result["admission"]["admitted"])
        self.assertEqual(result["admission"]["memoryRemainingBytes"], 4 * GIB)
        self.assertEqual(result["admission"]["filesystems"][0]["remainingBytes"], 10 * GIB)
        self.assertEqual(result["dockerEngineId"], ENGINE)
        self.assertEqual(result["toolingCgroupIds"], self.selection["toolingCgroupIds"])
        self.listener.return_value.__enter__.return_value.bind.assert_called_once_with(
            ("127.0.0.1", 18443)
        )
        attempt = Path(result["stateRoot"])
        self.assertEqual(attempt.parent, self.attempts)
        self.assertEqual(attempt.stat().st_mode & 0o777, 0o700)
        self.assertEqual(
            {path.name for path in attempt.iterdir()},
            {"selection.json", "admission-request.json", "admission.json"},
        )
        self.assertTrue(all(path.stat().st_mode & 0o777 == 0o600 for path in attempt.iterdir()))
        self.assertEqual(json.loads((attempt / "selection.json").read_text()), self.selection)
        self.assertEqual(json.loads((attempt / "admission.json").read_text()), result)
        request_data = json.loads((attempt / "admission-request.json").read_text())
        self.assertEqual(request_data["target"], "qual-demo-local")
        self.assertEqual(request_data["artifactDigest"], ARTIFACT)
        self.assertEqual(
            result["bootstrapArgv"],
            [
                "-m",
                "scripts.minimal_bootstrap",
                "qualify",
                "--consumer",
                "qual-demo",
                "--docker-context",
                "default",
                "--state-root",
                str(attempt),
                "--https-port",
                "18443",
                "--request",
                str(attempt / "admission-request.json"),
                "--host-id",
                BOOT,
            ],
        )
        self.assertEqual(
            shlex.split(result["bootstrapCommand"]),
            [
                "cd",
                "--",
                str(self.checkout),
                "&&",
                "uv",
                "run",
                "--locked",
                "--offline",
                "--no-sync",
                "python",
                "-B",
                *result["bootstrapArgv"],
            ],
        )

    def test_pinned_archive_must_include_nested_package_data_before_running_python(self):
        pin = self.selection["providerRevision"]
        path = "src/k8s_infrastructure_qualification/nested/rules.json"
        data = self.checkout / path
        data.parent.mkdir(parents=True)
        data.write_text("{}")
        (self.checkout / ".gitattributes").write_text(f"{path} export-ignore\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Excluded data")
        candidate = self.selection | {"providerRevision": self.git("rev-parse", "HEAD")}
        with self.assertRaisesRegex(ValueError, "rules.json.*missing from archive"):
            preparation.verify_artifact(self.checkout, candidate)
        self.assertEqual(self.selection["providerRevision"], pin)
        preparation.verify_artifact(self.checkout, self.selection)

    def test_refuses_oversized_artifact_probe_output(self):
        self.mock_host()
        (self.checkout / "scripts" / "minimal_bootstrap.py").write_text(
            "print('private-output' * 10000)\n"
        )
        self.git("add", "--all")
        self.git("commit", "-qm", "Oversized digest output")
        self.selection["providerRevision"] = self.git("rev-parse", "HEAD")
        code, result = self.prepare("--execute")
        self.assertEqual(code, 1)
        self.assertEqual(
            result["failure"], {"phase": "reviewed-provider", "category": "invalid-configuration"}
        )
        self.assertNotIn("private-output", json.dumps(result))
        self.assertEqual(list(self.attempts.iterdir()), [])
        self.command.assert_not_called()

    def test_refuses_unreviewed_provider_source_without_reserving_an_attempt(self):
        self.mock_host()
        revision = self.selection["providerRevision"]
        for field, foreign in (("providerRevision", "f" * 40), ("artifactDigest", BOOT)):
            with self.subTest(field=field):
                original = self.selection[field]
                self.selection[field] = foreign
                code, result = self.prepare("--execute")
                self.assertEqual(code, 1)
                self.assertEqual(result["failure"]["phase"], "reviewed-provider")
                self.selection[field] = original

        (self.checkout / "scripts" / "extra.py").touch()
        self.assertEqual(self.git("rev-parse", "HEAD"), revision)
        code, result = self.prepare("--execute")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "identity-mismatch")
        self.assertEqual(list(self.attempts.iterdir()), [])
        self.command.assert_not_called()

    def test_refuses_stale_boot_scope_and_foreign_daemon(self):
        self.mock_host()
        for change, foreign, phase in (
            ("boot", SCOPE, "host-identity"),
            ("engine_endpoint", "unix:///foreign.sock", "docker-daemon"),
            ("engine_id", "foreign-engine-id", "docker-daemon"),
        ):
            with self.subTest(change=change):
                original = getattr(self, change)
                setattr(self, change, foreign)
                code, result = self.prepare("--execute")
                self.assertEqual(code, 1)
                self.assertEqual(
                    result["failure"], {"phase": phase, "category": "identity-mismatch"}
                )
                self.assertNotIn("bootstrapArgv", result)
                setattr(self, change, original)

        self.selection["toolingCgroupIds"]["tools"] = SCOPE
        code, result = self.prepare("--execute")
        self.assertEqual(code, 1)
        self.assertEqual(
            result["failure"], {"phase": "tooling-scope", "category": "identity-mismatch"}
        )
        self.assertNotIn("bootstrapArgv", result)

    def test_refuses_replaced_reviewed_disk_even_if_the_path_matches(self):
        self.mock_host()
        path = Path(self.selection["disk"][0]["path"])
        path.rename(self.root / "original-store")
        path.mkdir()
        code, result = self.prepare("--execute")
        self.assertEqual(code, 1)
        self.assertEqual(
            result["failure"], {"phase": "physical-admission", "category": "identity-mismatch"}
        )
        self.assertNotIn("bootstrapArgv", result)

    def test_refuses_attempt_root_replaced_during_checkout_validation(self):
        original_root = self.root / "original-attempts"
        check = preparation.reviewed_checkout

        def redirected(*args):
            check(*args)
            self.attempts.rename(original_root)
            self.attempts.mkdir(mode=0o700)

        with patch.object(
            type(preparation.operations), "reviewed_checkout", side_effect=redirected
        ):
            code, result = self.prepare("--execute")
        self.assertEqual(code, 1)
        self.assertEqual(
            result["failure"], {"phase": "attempt-inputs", "category": "identity-mismatch"}
        )
        self.assertEqual(list(self.attempts.iterdir()), [])
        self.assertEqual(list(original_root.iterdir()), [])

    def test_timed_out_host_probe_keeps_inputs_and_withholds_bootstrap(self):
        self.mock_host()
        self.command.side_effect = subprocess.TimeoutExpired("docker", 1)
        code, result = self.prepare("--execute")
        self.assertEqual(code, 1)
        self.assertEqual(
            result["failure"], {"phase": "docker-daemon", "category": "timeout", "timedOut": True}
        )
        self.assertNotIn("bootstrapArgv", result)
        self.assertTrue((Path(result["stateRoot"]) / "admission-request.json").is_file())

    def test_refuses_occupied_port_and_unsupported_mount(self):
        self.mock_host()
        listener = self.listener.return_value.__enter__.return_value
        listener.bind.side_effect = OSError("address in use")
        code, result = self.prepare("--execute")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"], {"phase": "loopback-port", "category": "port-conflict"})
        self.command.assert_not_called()
        listener.bind.side_effect = None

        self.mounts.append((self.root / "images", "overlay"))
        code, result = self.prepare("--execute")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "unsupported-storage")
        self.assertNotIn("bootstrapArgv", result)

    def test_refuses_unpinned_kind_and_kubectl(self):
        self.mock_host()
        for tool, wrong in (("kind_version", "v0.30.0"), ("kubectl_version", "v1.36.0")):
            with self.subTest(tool=tool):
                pinned = getattr(self, tool)
                setattr(self, tool, wrong)
                code, result = self.prepare("--execute")
                self.assertEqual(code, 1)
                self.assertEqual(result["failure"]["phase"], "pinned-tools")
                self.assertNotIn("bootstrapArgv", result)
                setattr(self, tool, pinned)

    def test_refused_or_interrupted_retry_preserves_prior_inputs_and_receipts(self):
        self.mock_host()
        code, original = self.prepare("--execute")
        self.assertEqual(code, 0)
        first = Path(original["stateRoot"])
        retained = {path.name: path.read_bytes() for path in first.iterdir()}

        self.memory -= 1
        self.free_bytes -= 1
        code, refusal = self.prepare("--execute")
        self.assertEqual(code, 1)
        self.assertEqual(
            refusal["admission"]["reasons"], ["insufficient-memory", "insufficient-disk"]
        )
        self.assertNotIn("bootstrapArgv", refusal)
        self.assertNotEqual(refusal["stateRoot"], original["stateRoot"])

        with patch.object(host, "mem_available", side_effect=KeyboardInterrupt):
            code, cancelled = self.prepare("--execute")
        self.assertEqual(code, 1)
        self.assertEqual(cancelled["failure"]["category"], "cancelled")
        self.assertNotIn("bootstrapArgv", cancelled)
        self.assertEqual(len(list(self.attempts.iterdir())), 3)
        self.assertEqual({path.name: path.read_bytes() for path in first.iterdir()}, retained)
        for result in (refusal, cancelled):
            with self.subTest(result=result["stateRoot"]):
                attempt = Path(result["stateRoot"])
                self.assertEqual(json.loads((attempt / "admission.json").read_text()), result)
                self.assertTrue((attempt / "admission-request.json").is_file())

    def test_preparation_refuses_a_second_source_for_the_exact_port(self):
        code, result = self.prepare("--execute", "--https-port", "19443")
        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "invalid-configuration")
        self.assertEqual(list(self.attempts.iterdir()), [])

    def test_preparation_refuses_repeated_reviewed_input_flags(self):
        for flag, path in (
            ("--selection", self.selection_file),
            ("--provider-checkout", self.checkout),
        ):
            with self.subTest(flag=flag):
                code, result = self.prepare(flag, str(path))
                self.assertEqual(code, 1)
                self.assertEqual(result["failure"]["category"], "invalid-configuration")
        self.assertEqual(list(self.attempts.iterdir()), [])
