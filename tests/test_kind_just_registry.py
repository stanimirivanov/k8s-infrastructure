"""Exercise the registered provider against private, disposable checkouts."""

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from tests import test_kind_just as fixture


class RegistryTests(fixture.RegisteredKindFixture):
    def setUp(self):
        super().setUp()
        self.target, self.checkout, self.candidate = self.prepare_target("fleet", "fleet-sandbox")
        self.record = self.registrations / "fleet/sandbox.json"
        self.enterContext(patch.dict(os.environ, self.env, clear=True))

    def reserve(self):
        from src.k8s_infrastructure_provider.registered import register

        return register(self.provider, self.target, self.checkout, self.candidate)

    def test_retry_preserves_original_uid_and_bytes(self):
        self.assertEqual(self.reserve(), self.record)
        self.write_json(
            self.record, json.loads(self.record.read_bytes()) | {"kubeSystemUid": "uid-1"}
        )
        original = self.record.read_bytes()
        self.assertEqual(self.reserve(), self.record)
        self.assertEqual(self.record.read_bytes(), original)
        self.assertEqual(self.record.stat().st_mode & 0o777, 0o600)

    def test_lock_excludes_bash_and_releases_on_interruption(self):
        from src.k8s_infrastructure_provider.registered import locked_target

        self.reserve()
        lock = str(self.candidate.parent / "operation.lock")
        with (
            self.assertRaises(KeyboardInterrupt),
            locked_target(self.provider, self.target) as binding,
        ):
            self.assertEqual(binding["lock"], lock)
            self.assertEqual(
                self.command("bash", "-c", 'flock -n "$1" true', "_", lock).returncode, 1
            )
            raise KeyboardInterrupt
        self.assertEqual(self.command("flock", "-n", lock, "true").returncode, 0)

    def holder(self, path):
        import subprocess

        process = self.enterContext(
            subprocess.Popen(
                [
                    "bash",
                    "-c",
                    'umask 077; exec 8>>"$1"; flock 8 && echo locked; read -r done',
                    "_",
                    str(path),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env=self.env,
            )
        )
        self.addCleanup(process.communicate, b"done\n", 5)
        assert process.stdout is not None
        self.assertEqual(process.stdout.readline(), b"locked\n")
        return process

    def test_bash_locks_enforce_both_deadlines(self):
        from src.k8s_infrastructure_provider.registered import Refusal, locked_target

        self.reserve()
        for path, label in (
            (self.registrations / ".registry.lock", "registration directory"),
            (self.candidate.parent / "operation.lock", "target"),
        ):
            with self.subTest(label=label):
                self.holder(path)
                with (
                    patch(
                        "src.k8s_infrastructure_provider.registered._files.monotonic",
                        side_effect=[0, 14.99, 15],
                    ),
                    self.assertRaisesRegex(Refusal, label + " lock is busy"),
                ):
                    if label == "target":
                        with locked_target(self.provider, self.target):
                            self.fail("entered locked target")
                    else:
                        self.reserve()

    def test_rechecks_binding_after_bash_unlocks(self):
        from src.k8s_infrastructure_provider.registered import Refusal, locked_target

        self.reserve()
        holder = self.holder(self.candidate.parent / "operation.lock")

        def changed(_):
            self.write_json(
                self.record, json.loads(self.record.read_bytes()) | {"kubeSystemUid": "replacement"}
            )
            holder.terminate()
            holder.wait(timeout=5)

        with (
            patch("src.k8s_infrastructure_provider.registered._files.sleep", side_effect=changed),
            self.assertRaisesRegex(Refusal, "registration changed"),
        ):
            with locked_target(self.provider, self.target):
                self.fail("used replaced registration")

    def test_private_receipt_failure_never_truncates_original(self):
        from src.k8s_infrastructure_provider.registered import Refusal, read_receipt, write_receipt

        self.reserve()
        original = self.record.read_bytes()
        with patch("os.fsync", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            write_receipt(self.record, b"{}")
        self.assertEqual(self.record.read_bytes(), original)
        self.assertEqual(list(self.record.parent.iterdir()), [self.record])
        with self.assertRaises(Refusal):
            write_receipt(self.record, b"")
        alias = self.root / "alias"
        alias.hardlink_to(self.record)
        with self.assertRaises(Refusal):
            read_receipt(self.record)
        alias.unlink()
        alias.symlink_to(self.record)
        with self.assertRaises(Refusal):
            read_receipt(alias)
        write_receipt(self.record, b"[]")
        with self.assertRaises(Refusal):
            read_receipt(self.record)

    def test_rejects_candidate_changes_redirects_and_backend_aliases(self):
        from src.k8s_infrastructure_provider.registered import Refusal

        raw = json.loads(self.candidate.read_bytes())
        for change in (
            {"state": "relative"},
            {"lock": raw["state"] + ".backup"},
            {"target": "another"},
            {"lock": str(self.registrations / "lock")},
            {"dockerHost": "tcp://localhost"},
        ):
            self.write_json(self.candidate, raw | change)
            with self.subTest(change=change), self.assertRaises(Refusal):
                self.reserve()
        self.write_json(self.candidate, raw)
        self.write_tool(
            "docker",
            f'#!/bin/bash\necho fixture-daemon\nsed -i s/cluster/new/ "{self.candidate}"\n',
        )
        with self.assertRaisesRegex(Refusal, "candidate changed"):
            self.reserve()
        self.assertFalse(self.record.exists())

    def test_two_owners_cannot_share_name_port_or_paths(self):
        from src.k8s_infrastructure_provider.registered import Refusal, register
        from tests.test_kind_just_declarations import declaration_examples

        profile = declaration_examples()["kind-perfeng-checkout"] | {
            "metadataAudit": True,
            "databaseCapability": True,
            "clusterName": "fleet-disposable",
        }
        self.write_json(self.checkout / "targets/sandbox.json", profile)
        self.commit(self.checkout)
        self.reserve()
        target, checkout, candidate = self.prepare_target("other", "fleet-disposable")
        raw = json.loads(candidate.read_bytes())
        for change, reason in (
            ({}, "cluster name"),
            ({"clusterName": "other-disposable"}, "HTTPS port"),
            ({"clusterName": "other-disposable", "httpsPort": 18456}, "canonical path"),
        ):
            self.write_json(checkout / "targets/sandbox.json", profile | change)
            self.commit(checkout)
            if "httpsPort" in change:
                self.write_json(
                    candidate, raw | {"lock": str(self.candidate.parent / "operation.lock")}
                )
            with self.assertRaisesRegex(Refusal, reason):
                register(self.provider, target, checkout, candidate)
        (self.bin / "docker.id").write_text("different")
        with self.assertRaisesRegex(Refusal, "different registration"):
            self.reserve()
        self.write_json(candidate, raw)
        register(self.provider, target, checkout, candidate)

    def test_recovery_and_damaged_reservations(self):
        from src.k8s_infrastructure_provider.registered import Refusal, locked_target
        from tests.test_kind_just_declarations import declaration_examples

        profile = declaration_examples()["kind-recovery-qualification"]
        profile["audit"]["delegationClosure"] = True
        self.write_json(self.checkout / "targets/sandbox.json", profile)
        self.commit(self.checkout)
        self.reserve()
        row = json.loads(self.record.read_bytes())
        for change in (
            {"context": "other"},
            {"qualification": {}},
            {"qualification": {"consumer": "qual-demo", "httpsPort": -1}},
            {"qualification": row["qualification"] | {"auditPolicySha256": "bad"}},
            {"kubeSystemUid": "*"},
        ):
            self.write_json(self.record, row | change)
            with self.assertRaises(Refusal), locked_target(self.provider, self.target):
                self.fail("accepted damaged binding")
        self.write_json(self.record, row)
        pending = self.registrations / ".plans" / self.target / "active-destroy.json"
        pending.parent.mkdir(parents=True)
        pending.touch()
        with self.assertRaisesRegex(Refusal, "destroy is pending"):
            self.reserve()
        pending.unlink()
        (self.registrations / "alias").symlink_to(self.record.parent)
        with self.assertRaisesRegex(Refusal, "Redirected"):
            self.reserve()

    def test_context_and_tls_projection(self):
        from src.k8s_infrastructure_provider.registered import Refusal, config_identity

        tls = {"server": "https://127.0.0.1:1234", "certificate-authority-data": "AAAA"}
        config = {
            "contexts": [{"name": "kind-test", "context": {"cluster": "local", "user": "local"}}],
            "clusters": [{"name": "local", "cluster": tls}],
            "users": [
                {
                    "name": "local",
                    "user": {"client-key-data": "private", "client-certificate-data": "private"},
                }
            ],
        }
        self.assertEqual(
            config_identity(config, "kind-test"), {"server": tls["server"], "ca": "AAAA"}
        )
        with self.assertRaises(Refusal):
            config_identity(config, "unexpected")
        for field in (
            "server",
            "proxy-url",
            "tls-server-name",
            "certificate-authority",
            "insecure-skip-tls-verify",
            "certificate-authority-data",
        ):
            with (
                self.subTest(field=field),
                patch.dict(tls, {field: "!"}),
                self.assertRaises(Refusal),
            ):
                config_identity(config, "kind-test")

    def test_dirty_inputs_invalid_pins_and_daemon_responses(self):
        from src.k8s_infrastructure_provider.registered import Refusal, observe_daemon

        for response in ("echo 'bad daemon'", "exit 1"):
            self.write_tool("docker", "#!/bin/bash\n" + response + "\n")
            with self.assertRaises(Refusal):
                observe_daemon("unix:///fixture/docker.sock")
        pin = self.checkout / "deployments/infrastructure.json"
        original = json.loads(pin.read_bytes())
        self.write_json(pin, {})
        with self.assertRaisesRegex(Refusal, "clean"):
            self.reserve()
        self.commit(self.checkout)
        with self.assertRaisesRegex(Refusal, "pin must"):
            self.reserve()
        original["source"]["revision"] = "1" * 40
        self.write_json(pin, original)
        self.commit(self.checkout)
        with self.assertRaisesRegex(Refusal, "unavailable"):
            self.reserve()
        pin.unlink()
        self.commit(self.checkout)
        with self.assertRaisesRegex(Refusal, "regular Git"):
            self.reserve()

    def test_uid_observation_is_bound_and_redacts_tool_failures(self):
        from src.k8s_infrastructure_provider.registered import Refusal, live_uid

        config = self.candidate.parent / "kubeconfig"
        config.touch(mode=0o600)

        def observe(expected):
            return live_uid(config, "kind-fleet", self.home, expected=expected)

        self.assertEqual(observe(""), "fixture-kube-system-uid")
        self.assertEqual(observe("fixture-kube-system-uid"), "fixture-kube-system-uid")
        with self.assertRaisesRegex(Refusal, "differs"):
            observe("different")
        (self.bin / "kubectl.uid").write_text("*")
        with self.assertRaisesRegex(Refusal, "invalid"):
            observe("")
        self.write_tool("kubectl", "#!/bin/bash\necho private-sentinel >&2\nexit 1\n")
        with self.assertRaisesRegex(Refusal, "^Could not read the live kube-system UID.$"):
            observe("")

    def worker(self):
        import io
        import runpy
        import signal
        from contextlib import redirect_stderr, redirect_stdout

        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        self.addCleanup(os.umask, os.umask(0o077))

        def invoke(*args, source=b"", status=0):
            output = io.BytesIO()
            errors = io.StringIO()
            with (
                patch.object(sys, "argv", ["worker", str(self.provider), *map(str, args)]),
                patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(source))),
                redirect_stdout(io.TextIOWrapper(output, write_through=True)) as stream,
                redirect_stderr(errors),
                self.assertRaises(SystemExit) as exit_code,
            ):
                runpy.run_module("src.k8s_infrastructure_provider.registered", run_name="__main__")
            self.assertEqual(exit_code.exception.code, status, errors.getvalue())
            self.assertNotIn("sensitive-sentinel", errors.getvalue())
            return stream.buffer.getvalue()

        return invoke

    def test_shared_destroy_snapshot_and_approval_match_registered_state(self):
        import hashlib

        invoke = self.worker()
        self.reserve()
        revision = invoke("revision", self.checkout).decode().strip()
        create = Path(invoke("plan", self.target, self.checkout).decode().strip()).with_name(
            "saved.tfplan"
        )
        sha = hashlib.sha256(create.read_bytes()).hexdigest()
        invoke("apply", self.target, create, sha, "operator", "2026-03-01T10:11:12Z")
        data = self.record.read_bytes()
        state = Path(json.loads(data)["state"])
        prior = hashlib.sha256(state.read_bytes()).hexdigest()
        folder = create.parent.parent / "destroy.fixture"
        folder.mkdir(mode=0o700)
        invoke("stage", folder, revision, prior, "destroy", source=data)
        saved = folder / "saved.tfplan"
        saved.write_bytes(b"fixture ciphertext")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        review = invoke("publish", folder, revision, "", "destroy", source=data)
        self.assertEqual(Path(review.decode().strip()), folder / "REVIEW.md")
        binding = json.loads(invoke("load-plan", saved, digest, "destroy", source=data))
        self.assertEqual(binding["priorStateSha256"], prior)
        operation = json.loads(
            invoke("operation", folder, revision, digest, "destroy", source=data)
        )
        self.assertEqual(operation["planSha256"], digest)
        self.assertEqual(operation["state"], str(state))
        self.assertFalse(invoke("load-plan", saved, digest, "create", source=data, status=1))

    def test_database_bootstrap_requires_matching_completed_evidence(self):
        import hashlib

        invoke = self.worker()
        path = self.checkout / "targets/sandbox.json"
        self.write_json(
            path,
            json.loads(path.read_bytes())
            | {"profile": "kind-perfeng-checkout", "databaseCapability": True, "httpsPort": 18455},
        )
        self.commit(self.checkout)
        self.reserve()
        revision = invoke("revision", self.checkout).decode().strip()
        plan = Path(invoke("plan", self.target, self.checkout).decode().strip()).with_name(
            "saved.tfplan"
        )
        sha = hashlib.sha256(plan.read_bytes()).hexdigest()
        invoke("apply", self.target, plan, sha, "operator", "2026-03-01T10:11:12Z")
        data = self.record.read_bytes()
        self.assertFalse(invoke("database", revision, source=data))
        observed = plan.with_name("identity-observed.json")
        self.write_json(observed, json.loads(observed.read_bytes()) | {"kubeSystemUid": "other"})
        self.assertFalse(invoke("database", revision, source=data, status=1))
        observed.unlink()
        self.assertFalse(invoke("database", revision, source=data, status=1))

    def test_checkout_adapter_round_trips_records_and_rejects_bad_inputs(self):
        import hashlib

        invoke = self.worker()
        self.assertEqual(
            invoke("register", self.target, self.checkout, self.candidate),
            bytes(self.record) + b"\n",
        )
        data = self.record.read_bytes()
        self.assertEqual(invoke("read", self.record), data)
        self.assertEqual(
            invoke("load", self.registrations, self.checkout, self.record, self.target), data
        )
        row = json.loads(data)
        state = Path(row["state"])
        for reserved in (
            state,
            Path(row["kubeconfig"]),
            Path(str(state) + ".backup"),
            state.with_name("." + state.name + ".lock.info"),
        ):
            reserved.touch(mode=0o600)
            self.assertFalse(invoke("plan", self.target, self.checkout, status=1))
            reserved.unlink()
        review = Path(invoke("plan", self.target, self.checkout).decode().strip())
        plan = review.with_name("saved.tfplan")
        sha = hashlib.sha256(plan.read_bytes()).hexdigest()
        self.assertFalse(invoke("verify", self.target, plan, status=1))
        self.assertFalse(invoke("approval", "operator", "2026-03-01T10:11:12Z"))
        marker = self.bin / "tofu.repeat-exit"
        marker.write_text("2")
        self.assertFalse(
            invoke("apply", self.target, plan, sha, "operator", "2026-03-01T10:11:12Z", status=2)
        )
        marker.unlink()
        self.assertIn(b"zero changes", invoke("verify", self.target, plan))
        binding = invoke("load-plan", plan, "", "create", source=self.record.read_bytes())
        self.assertEqual(
            json.loads(binding), json.loads(review.with_name("binding.json").read_bytes())
        )
        self.assertFalse(invoke("backend", state, source=b"sensitive-sentinel", status=1))
        self.assertFalse(invoke("version", source=b"{}", status=1))
        self.assertFalse(invoke("shape", review.parent, "destroy", source=b"{}", status=1))
        revision = invoke("revision", self.checkout).decode().strip()
        self.assertEqual(
            json.loads(
                invoke("review", self.checkout, revision, "targets/sandbox.json", self.target)
            )["revision"],
            self.provider_revision,
        )
        self.assertEqual(invoke("daemon", "unix:///fixture/docker.sock"), b"fixture-daemon\n")
        receipt = self.candidate.parent / "receipt"
        invoke("write", receipt, source=data)
        self.assertEqual(receipt.read_bytes(), data)
        self.assertFalse(invoke("absent", "kind-baseline", "occupied", source=data))
        self.assertFalse(invoke("managed", self.home, source=data, status=1))
        self.assertFalse(invoke("managed", self.home, source=self.record.read_bytes()))
        self.assertFalse(invoke("managed", self.home, source=b"sensitive-sentinel", status=1))
        self.assertFalse(invoke("not-an-operation", status=1))

    def test_rejects_replaced_lock_and_redirected_state_parent(self):
        from src.k8s_infrastructure_provider.registered import Refusal, locked_target

        self.reserve()
        lock = self.candidate.parent / "operation.lock"
        holder = self.holder(lock)

        def replace(_):
            lock.rename(lock.with_suffix(".old"))
            lock.touch(mode=0o600)
            holder.terminate()
            holder.wait(timeout=5)

        with (
            patch("src.k8s_infrastructure_provider.registered._files.sleep", side_effect=replace),
            self.assertRaisesRegex(Refusal, "Lock path changed"),
        ):
            with locked_target(self.provider, self.target):
                self.fail("entered replaced lock")
        moved = self.candidate.parent.rename(self.root / "moved")
        self.candidate.parent.symlink_to(moved)
        with self.assertRaisesRegex(Refusal, "canonical"):
            with locked_target(self.provider, self.target):
                self.fail("entered redirected path")


class InstalledRegistrationTests(fixture.RegisteredKindFixture):
    def test_selected_checkout_from_outside(self):
        target, checkout, candidate = self.prepare_target("fleet", "fleet-sandbox")
        command = Path(sys.executable).with_name("k8s-infrastructure")
        routes = [
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('src.k8s_infrastructure_provider',run_name='__main__')",
                str(self.provider),
            ]
        ]
        if command.is_file():
            routes = [
                [str(command)],
                [sys.executable, "-I", "-B", "-m", "k8s_infrastructure_provider"],
            ]
        args = ["register", "--provider", str(self.provider), target, checkout.name, str(candidate)]
        for route in routes:
            result = self.command(*route, *args, cwd=self.root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, str(self.registrations / "fleet/sandbox.json") + "\n")
        removed = self.provider / "src/k8s_infrastructure_provider/registered/_registry.py"
        removed.rename(self.root / "missing.py")
        result = self.command(*routes[0], *args, cwd=self.root)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("registered._registry", result.stderr)
