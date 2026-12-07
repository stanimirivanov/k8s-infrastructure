"""Exercise the reviewed staging command using private attempt fixtures."""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import minimal_bootstrap
from scripts.capabilities.host_admission import observation as host
from scripts.capabilities.host_admission import policy as admission
from scripts.providers.local_kind import runtime, state
from scripts.providers.local_kind.minimal_demo import bootstrap, docker, network
from scripts.providers.local_kind.profile import (
    LABEL,
    MINIMAL_PROFILE,
    Target,
    identity,
    load_profile,
)
from tests.test_host_admission import GIB, request

ARTIFACT = "sha256:" + "a" * 64
BOOT = "sha256:" + "b" * 64
SCOPE = "sha256:" + "c" * 64
ENGINE_ID = "fixture-daemon"
ENDPOINT = "unix:///var/run/docker.sock"
REVISION = "d" * 40
IMAGE = "quay.io/cilium/cilium:v1.19.0@sha256:" + "e" * 64
CONFIG = "sha256:" + "f" * 64
REPO_DIGEST = IMAGE.split(":v")[0] + "@" + IMAGE.split("@")[1]
INCARNATION = "10000000-0000-0000-0000-000000000001"


class ReviewedImageStagingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.attempt = self.root / "qual-staging-local-0123456789abcdef"
        self.attempt.mkdir(mode=0o700)
        self.inventory = self.attempt / "network-images.json"

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")
        path.chmod(0o600)

    def invoke(self, *args, phase="network"):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = minimal_bootstrap.main(
                [
                    "stage-images",
                    "--state-root",
                    str(self.attempt),
                    "--phase",
                    phase,
                    "--inventory",
                    str(self.inventory),
                    *args,
                ]
            )
        return code, json.loads(output.getvalue())

    def test_refuses_mutable_image_without_provider_access_or_attempt_writes(self):
        self.write(
            self.inventory,
            {
                "control-plane": ["quay.io/cilium/cilium:latest"],
                "worker": ["quay.io/cilium/cilium:latest"],
            },
        )
        before = set(self.attempt.iterdir())

        with patch.object(runtime, "run", side_effect=AssertionError("provider access")):
            code, result = self.invoke("--execute", "--inventory-digest", "sha256:" + "f" * 64)

        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "unreviewed-image-digest")
        self.assertEqual(set(self.attempt.iterdir()), before)

    def prepare_attempt(self):
        target = self.target = Target(
            "qual-staging", "default", self.attempt, MINIMAL_PROFILE, 18443
        )
        self.request = selected = request()
        selected.update(target=target.name, artifactDigest=ARTIFACT)
        selected["memory"][2]["cgroup"] = "/sys/fs/cgroup/staging.scope"
        disk_ids = {}
        for item in selected["disk"]:
            path = self.root / item["id"]
            path.mkdir()
            item["path"] = str(path)
            info = path.stat()
            disk_ids[item["id"]] = admission.digest([BOOT, info.st_dev, info.st_ino])
        self.selection = selection = {
            "version": 1,
            "providerRevision": REVISION,
            "artifactDigest": ARTIFACT,
            "consumer": target.consumer,
            "dockerContext": target.docker_context,
            "dockerEndpoint": ENDPOINT,
            "dockerEngineId": ENGINE_ID,
            "loopbackHttpsPort": target.https_port,
            "hostId": BOOT,
            "toolingCgroupIds": {"tools": SCOPE},
            "diskPhysicalIds": disk_ids,
            "attemptsRoot": str(self.root),
            "memory": selected["memory"],
            "disk": selected["disk"],
        }
        decision = {
            "admitted": True,
            "requestDigest": admission.digest(selected),
            "artifactDigest": ARTIFACT,
            "target": target.name,
            "hostId": BOOT,
            "filesystems": [{"filesystemId": admission.digest([BOOT, self.root.stat().st_dev])}],
        }
        self.write(self.attempt / "selection.json", selection)
        self.write(self.attempt / "admission-request.json", selected)
        self.write(
            self.attempt / "admission.json",
            {
                **bootstrap.preview(target, "prepare"),
                "stateRoot": str(self.attempt),
                "kubeconfig": str(target.path("kubeconfig")),
                "providerCheckout": str(self.root / "reviewed-provider"),
                "context": target.context,
                "profileDigest": identity(target)["profileDigest"],
                "providerRevision": REVISION,
                "artifactDigest": ARTIFACT,
                "artifactVerified": True,
                "selectionDigest": admission.digest(selection),
                "requestDigest": admission.digest(selected),
                "liveAdmission": True,
                "dockerEndpoint": ENDPOINT,
                "dockerEngineId": ENGINE_ID,
                "hostId": BOOT,
                "toolingCgroupIds": selection["toolingCgroupIds"],
                "diskPhysicalIds": selection["diskPhysicalIds"],
                "dockerStoreIds": {},
                "admission": decision,
            },
        )
        self.owner = owner = state.reserve(target, ENDPOINT)
        directory = bootstrap.artifact_path(target, "bounded-docker")
        directory.mkdir(mode=0o700)
        journals = []
        for digit, role in (("1", "control-plane"), ("2", "worker")):
            name = f"{target.name}-{role}"
            item = {
                "name": name,
                "id": digit * 64,
                "role": role,
                "phase": "started",
                "nonce": owner["nonce"],
                "target": target.name,
            }
            journals.append(item)
            docker.write_receipt(directory / f"{name}.json", item, exclusive=True)
        self.journals = journals
        self.kubeconfig = json.dumps(
            {"current-context": target.context, "clusters": [{"name": target.context}]}
        )
        target.path("kubeconfig").write_text(self.kubeconfig)
        owner.update(
            phase="provisioned",
            nodeIds={item["name"]: item["id"] for item in journals},
            incarnation=INCARNATION,
        )
        state.save(target, owner)
        self.kernel = {
            item["name"]: {
                "id": item["id"],
                "cgroupIdentity": SCOPE,
                "startedAt": "2026-01-01T00:00:00Z",
            }
            for item in journals
        }
        self.write(
            bootstrap.artifact_path(target, "bootstrap.json"),
            {
                **identity(target),
                "nonce": owner["nonce"],
                "artifactDigest": ARTIFACT,
                "sourceProvenance": {
                    "sourceBinding": "git-observed",
                    "providerRevision": REVISION,
                    "providerDirty": False,
                },
                "phase": "pre-cilium-allocatable",
                "stage": "pre-cilium",
                "coldBootstrapQualified": True,
                "admission": decision,
                "allocatable": {
                    "cluster": target.name,
                    "incarnation": INCARNATION,
                    "nodes": {
                        "control-plane": {
                            "schedulerEnvelope": {
                                "cpuMillicores": 1750,
                                "memoryBytes": 3484 * 1024**2,
                            }
                        },
                        "worker": {
                            "schedulerEnvelope": {
                                "cpuMillicores": 1750,
                                "memoryBytes": 7580 * 1024**2,
                            }
                        },
                    },
                },
                "nodes": journals,
                "kernelEvidence": self.kernel,
            },
        )
        self.write(self.inventory, {"control-plane": [IMAGE], "worker": [IMAGE]})

    def test_preview_binds_exact_attempt_and_changed_inventory_refuses_offline(self):
        self.prepare_attempt()
        before = set(self.attempt.rglob("*"))

        with patch.object(runtime, "run", side_effect=AssertionError("provider access")):
            code, preview = self.invoke()
            self.assertEqual(code, 0)
            self.assertEqual(preview["providerRevision"], REVISION)
            self.assertEqual(preview["artifactDigest"], ARTIFACT)
            self.assertEqual(preview["nodeIds"], self.owner["nodeIds"])
            self.assertEqual(preview["incarnation"], INCARNATION)
            self.assertEqual(preview["status"], "preview")
            self.write(self.inventory, {"control-plane": [IMAGE], "worker": [IMAGE[:-1] + "a"]})
            code, refused = self.invoke(
                "--execute", "--inventory-digest", preview["inventoryDigest"]
            )

        self.assertEqual(code, 1)
        self.assertEqual(refused["failure"]["category"], "inventory-changed")
        self.assertEqual(set(self.attempt.rglob("*")), before)

    def execute(self, *, phase="network"):
        code, preview = self.invoke(phase=phase)
        self.assertEqual(code, 0)
        return self.invoke(
            "--execute", "--inventory-digest", preview["inventoryDigest"], phase=phase
        )

    def test_refuses_wrong_daemon_and_retains_private_phase_receipt(self):
        self.prepare_attempt()
        calls = []

        def wrong_daemon(args, **kwargs):
            calls.append(args)
            if args[:4] == ["docker", "context", "inspect", "default"]:
                return json.dumps(ENDPOINT)
            if args[:5] == ["docker", "--context", "default", "info", "--format"]:
                self.assertEqual(args[5], "{{json .ID}}")
                return json.dumps("other-daemon")
            raise AssertionError(f"Unexpected provider access: {args}")

        with (
            patch.object(host, "host_id", return_value=BOOT),
            patch.object(runtime, "run", side_effect=wrong_daemon),
        ):
            code, result = self.execute()

        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "identity-mismatch")
        self.assertEqual(result["failure"]["phase"], "live-identity")
        self.assertEqual(len(calls), 2)
        receipt = Path(result["receipt"])
        self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(receipt.read_text())["status"], "incomplete")

    def fake_provider(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.calls = []
        self.cache = {item["id"] for item in self.journals}
        self.foreign = False
        self.replace_after_cache_read = False
        self.pull_error = None
        self.bad_digest = False
        stack.enter_context(patch.object(runtime, "run", side_effect=self.provider))
        stack.enter_context(
            patch.object(network, "checked_output", side_effect=self.bound_image_command)
        )
        stack.enter_context(patch.object(host, "host_id", return_value=BOOT))
        stack.enter_context(patch.object(host, "mem_available", return_value=8 * GIB))
        stack.enter_context(
            patch.object(host, "memory_observation", return_value={"tools": {"cgroupId": SCOPE}})
        )
        stack.enter_context(patch.object(bootstrap, "node_metrics", return_value=self.kernel))
        stack.enter_context(patch.object(bootstrap, "physical_engine", return_value={}))
        stack.enter_context(
            patch("os.statvfs", return_value=SimpleNamespace(f_bavail=20 * GIB, f_frsize=1))
        )

    def provider(self, args, **kwargs):
        self.calls.append(args)
        self.assertEqual(kwargs["docker_context"], self.target.docker_context)
        self.assertGreater(kwargs["timeout"], 0)
        if args == ["kind", "version"]:
            return "kind v0.31.0 go1.25 linux/amd64"
        if args == ["kind", "get", "clusters"]:
            return self.target.name
        if args == ["kind", "get", "nodes", "--name", self.target.name]:
            return "\n".join(self.owner["nodeIds"])
        if args == ["kind", "get", "kubeconfig", "--name", self.target.name]:
            return self.kubeconfig
        if args[0] == "kubectl":
            return self.kubernetes(args[5:])
        if args[:4] == ["docker", "context", "inspect", "default"]:
            return json.dumps(ENDPOINT)
        if args[:5] == ["docker", "--context", "default", "info", "--format"]:
            if args[5] == "{{json .ID}}":
                return json.dumps(ENGINE_ID)
            return json.dumps({"os": "linux", "architecture": "amd64"})
        if args[:5] == ["docker", "--context", "default", "inspect", "--format"]:
            item = next(journal for journal in self.journals if journal["name"] == args[-1])
            return self.node(item)
        if args[:4] == ["docker", "--host", ENDPOINT, "exec"]:
            return self.runtime_image(args[4], args[5:])
        raise AssertionError(f"Unexpected provider access: {args}")

    def kubernetes(self, args):
        if args[:3] == ["get", "namespace", "kube-system"]:
            return INCARNATION
        self.assertEqual(args, ["--request-timeout=30s", "get", "nodes", "-o", "json"])
        items = []
        for number, item in enumerate(self.journals):
            items.append(
                {
                    "metadata": {
                        "name": item["name"],
                        "uid": f"20000000-0000-0000-0000-00000000000{number}",
                        "labels": {
                            "kubernetes.io/os": "linux",
                            "kubernetes.io/arch": "amd64",
                            LABEL: self.target.consumer,
                            "k8s-infrastructure.io/role": item["role"],
                        },
                    },
                    "status": {
                        "nodeInfo": {"kubeletVersion": "v1.35.0"},
                        "conditions": [
                            {"type": kind, "status": "False"}
                            for kind in ("MemoryPressure", "DiskPressure", "PIDPressure")
                        ],
                    },
                }
            )
        return json.dumps({"items": items})

    def node(self, item):
        profile = load_profile(name=MINIMAL_PROFILE)
        role = item["role"]
        ports = (
            {"8443/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18443"}]}
            if role == "worker"
            else {"6443/tcp": [{"HostIp": "127.0.0.1", "HostPort": "12345"}]}
        )
        return json.dumps(
            {
                "id": "0" * 64 if self.foreign and role == "worker" else item["id"],
                "name": f"/{item['name']}",
                "cluster": self.target.name,
                "role": role,
                "image": profile["nodeImage"],
                "ports": ports,
            }
        )

    def bound_image_command(self, args, cwd, *, env, timeout, limit):
        self.assertNotIn("DOCKER_CONTEXT", env)
        self.assertLessEqual(timeout, 130)
        self.assertLessEqual(limit, 262144)
        return self.provider(
            args, docker_context=self.target.docker_context, timeout=timeout
        ).encode()

    def runtime_image(self, node_id, args):
        self.assertIn(node_id, self.owner["nodeIds"].values())
        command = ["crictl", "--image-endpoint", "unix:///run/containerd/containerd.sock"]
        image = {
            "id": CONFIG,
            "repoDigests": [REPO_DIGEST if not self.bad_digest else REPO_DIGEST[:-1] + "a"],
            "repoTags": [IMAGE.split("@")[0]],
        }
        if args == [*command, "images", "-o", "json"]:
            if self.replace_after_cache_read:
                self.foreign = True
            return json.dumps({"images": [image] if node_id in self.cache else []})
        if args == [*command, "inspecti", "-o", "json", IMAGE]:
            self.assertIn(node_id, self.cache)
            return json.dumps({"status": image})
        if args[:3] == ["timeout", "--signal=TERM", "--kill-after=5s"]:
            self.assertEqual(args[4:], [*command, "pull", IMAGE])
            self.cache.add(node_id)
            if self.pull_error:
                raise self.pull_error
            return ""
        raise AssertionError(f"Unexpected image operation: {args}")

    def test_existing_cache_reports_actual_digests_without_pulling(self):
        self.prepare_attempt()
        self.fake_provider()

        code, result = self.execute()

        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "staged")
        self.assertFalse(any("pull" in args for args in self.calls))
        self.assertEqual(set(result["nodes"]), set(self.owner["nodeIds"]))
        for images in result["nodes"].values():
            self.assertEqual(
                images[IMAGE],
                {"configDigest": CONFIG, "repoDigest": REPO_DIGEST, "outcome": "already-cached"},
            )

    def test_refuses_foreign_live_node_before_any_cache_access(self):
        self.prepare_attempt()
        self.fake_provider()
        self.foreign = True

        code, result = self.execute()

        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "identity-mismatch")
        self.assertFalse(any("crictl" in args for args in self.calls))

    def test_interruption_preserves_evidence_and_blocks_new_pulls_until_safe(self):
        self.prepare_attempt()
        self.fake_provider()
        self.cache.clear()
        self.pull_error = KeyboardInterrupt()

        stopped, interrupted = self.execute()
        self.assertEqual(stopped, 1)
        self.assertEqual(interrupted["failure"], {"phase": "image-pull", "category": "cancelled"})
        self.assertEqual(interrupted["pendingPull"]["id"], "1" * 64)
        self.assertEqual(interrupted["pendingPull"]["image"], IMAGE)
        first = Path(interrupted["receipt"])
        original = first.read_bytes()
        self.assertEqual(sum("pull" in args for args in self.calls), 1)

        self.pull_error = None
        stopped, blocked = self.execute()
        self.assertEqual(stopped, 1)
        self.assertEqual(blocked["failure"]["category"], "earlier-pull-pending")
        self.assertEqual(sum("pull" in args for args in self.calls), 1)

        # The in-node time bound has elapsed. The first pull's cache hit
        # and a newly completed pull on the worker are separately proved.
        with patch(
            "time.monotonic", return_value=interrupted["pendingPull"]["retryAfterMonotonic"] + 1
        ):
            code, staged = self.execute()
        self.assertEqual(code, 0)
        self.assertEqual(
            staged["nodes"][f"{self.target.name}-control-plane"][IMAGE]["outcome"], "already-cached"
        )
        self.assertEqual(staged["nodes"][f"{self.target.name}-worker"][IMAGE]["outcome"], "pulled")
        self.assertEqual(first.read_bytes(), original)
        self.assertNotEqual(staged["receipt"], str(first))

    def test_reports_in_node_timeout_without_claiming_pull_completed(self):
        self.prepare_attempt()
        self.fake_provider()
        self.cache.clear()
        self.pull_error = subprocess.CalledProcessError(124, ["docker"])

        code, result = self.execute()

        self.assertEqual(code, 1)
        self.assertEqual(
            result["failure"], {"phase": "image-pull", "category": "timeout", "timedOut": True}
        )
        self.assertEqual(result["nodes"], {})
        self.assertIn("pendingPull", result)

    def test_unreviewed_cache_digest_never_triggers_a_pull(self):
        self.prepare_attempt()
        self.fake_provider()
        self.bad_digest = True

        code, result = self.execute()

        self.assertEqual(code, 1)
        self.assertEqual(
            result["failure"], {"phase": "image-cache", "category": "unreviewed-image-digest"}
        )
        self.assertFalse(any("pull" in args for args in self.calls))

    def test_rechecks_ownership_after_cache_miss_before_pull(self):
        self.prepare_attempt()
        self.fake_provider()
        self.cache.clear()
        self.replace_after_cache_read = True

        code, result = self.execute()

        self.assertEqual(code, 1)
        self.assertEqual(result["failure"]["category"], "identity-mismatch")
        self.assertEqual(result["failure"]["phase"], "live-identity")
        self.assertNotIn("pendingPull", result)
        self.assertFalse(any("pull" in args for args in self.calls))

    def test_database_delegation_and_argo_stage_only_the_worker(self):
        self.prepare_attempt()
        self.fake_provider()
        self.write(self.inventory, {"control-plane": [], "worker": [IMAGE]})

        for phase in ("database", "delegation", "argo"):
            with self.subTest(phase=phase):
                self.calls.clear()
                code, result = self.execute(phase=phase)

                self.assertEqual(code, 0)
                self.assertEqual(result["phase"], phase)
                self.assertEqual(set(result["nodes"]), {f"{self.target.name}-worker"})
                self.assertEqual({args[4] for args in self.calls if "crictl" in args}, {"2" * 64})
