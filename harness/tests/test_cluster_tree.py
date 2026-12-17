"""Exercise the declarative boundary through the public offline check."""

import subprocess
from pathlib import Path

from harness.tests.test_stages import HarnessCheckout


class ClusterTreeTests(HarnessCheckout):
    def write(self, name: str, data: str) -> Path:
        path = self.checkout / "clusters" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")
        return path

    def test_inventory_registration_cannot_approve_a_new_host_implementation(self) -> None:
        manifest = self.checkout / "harness/manifest.toml"
        manifest.write_text(
            manifest.read_text().replace(
                "[inventory.shell]",
                '[inventory.shell]\n"clusters/new/helper.sh" = "registered-kind"',
            )
        )
        self.write("new/helper.sh", "touch private-marker\n")
        self.write("new/hidden.py", "import os\n")
        self.write("new/task.just", "set positional-arguments\n")
        self.write("new/worker", "touch private-marker\n")
        self.write("new/helper.go", "package main\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        for name in ("helper.sh", "hidden.py", "task.just", "worker", "helper.go"):
            self.assertIn(f"clusters/new/{name}: clusters/ is declarative", result.stderr)
        self.assertFalse((self.checkout / "private-marker").exists())
        self.assertNotIn("private-marker", result.stdout + result.stderr)

    def test_registered_libraries_and_just_bodies_are_frozen_until_removed(self) -> None:
        directory = "local-kind/registered-kind"
        library = self.write(f"{directory}/lib/plans.sh", "legacy() { :; }\n")
        adapter = self.write(f"{directory}/adapter.just", "_kind *args:\n    true\n")
        self.commit_fixture()
        self.assertEqual(self.harness("check", "script-sprawl").returncode, 0)
        library.write_text("legacy() { touch private-marker; }\n")
        adapter.write_text("_kind *args:\n    touch private-marker\n")
        self.write(f"{directory}/lib/argocd.sh", "added() { :; }\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        for name in ("plans.sh", "adapter.just", "argocd.sh"):
            self.assertIn(f"{name}: clusters/ is declarative. Frozen", result.stderr)
        self.assertFalse((self.checkout / "private-marker").exists())
        self.assertNotIn("private-marker", result.stdout + result.stderr)
        removed = self.write(f"{directory}/lib/apply.sh", "true\n")
        self.assertIn(
            "apply.sh: clusters/ is declarative", self.harness("check", "script-sprawl").stderr
        )
        removed.unlink()
        teardown = self.write(f"{directory}/lib/teardown.sh", "true\n")
        self.assertIn(
            "teardown.sh: clusters/ is declarative", self.harness("check", "script-sprawl").stderr
        )
        teardown.unlink()
        library.unlink()
        adapter.unlink()
        (library.parent / "argocd.sh").unlink()
        self.assertEqual(self.harness("check", "script-sprawl").returncode, 0)

    def test_destroy_migration_freezes_each_compatibility_adapter(self) -> None:
        # Use a synthetic predecessor so archive tests need no Git history.
        guard = self.checkout / "harness/sprawl.py"
        files = []
        for name, before in (
            ("run.sh", "6bbbfd601d57fef752825a95647b4b8e235ecc5a"),
            ("lib/registration.sh", "a4435316e271c836906872ccadce9c0fdbde9ee8"),
            ("lib/plans.sh", "e9a146d9da0fea00822429a6d389aff21b597ea6"),
        ):
            relative = "local-kind/registered-kind/" + name
            path = self.write(relative, "legacy " + name + "\n")
            if name == "run.sh":
                path.chmod(0o755)
            oid = subprocess.check_output(
                ["git", "hash-object", path], cwd=self.checkout, text=True, timeout=5
            ).strip()
            guard.write_text(guard.read_text().replace(before, oid))
            files.append(
                (path, (Path(__file__).resolve().parents[2] / "clusters" / relative).read_text())
            )
        self.commit_fixture()
        for path, updated in files:
            path.write_text(updated)
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 0, result.stderr)
        for path, updated in files:
            path.write_text(updated + "# unrelated change\n")
            self.assertIn("Frozen", self.harness("check", "script-sprawl").stderr)
            subprocess.run(["git", "add", path], cwd=self.checkout, check=True, timeout=5)
            path.write_text(updated)
            self.assertIn("Frozen", self.harness("check", "script-sprawl").stderr)
            subprocess.run(["git", "add", path], cwd=self.checkout, check=True, timeout=5)
        self.write("local-kind/registered-kind/lib/validate_declaration.py", "pass\n")
        self.assertIn(
            "validate_declaration.py: clusters/ is declarative",
            self.harness("check", "script-sprawl").stderr,
        )

    def test_staged_shell_edit_cannot_hide_behind_restored_working_bytes(self) -> None:
        library = self.write("local-kind/registered-kind/lib/argocd.sh", "true\n")
        self.commit_fixture()
        library.write_text("false\n")
        subprocess.run(["git", "add", "."], cwd=self.checkout, check=True, timeout=5)
        library.write_text("true\n")
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("argocd.sh: clusters/ is declarative. Frozen", result.stderr)

    def test_refuses_redirects_and_executable_data_even_when_registered(self) -> None:
        direct = self.write("future/direct.yaml", "kind: ConfigMap\n")
        indexed = self.write("future/indexed.yaml", "kind: ConfigMap\n")
        manifest = self.checkout / "harness/manifest.toml"
        manifest.write_text(
            manifest.read_text().replace(
                "[inventory.executable]",
                '[inventory.executable]\n"clusters/future/direct.yaml" = "operational"\n'
                '"clusters/future/indexed.yaml" = "operational"',
            )
        )
        self.commit_fixture()
        direct.chmod(0o755)
        subprocess.run(
            ["git", "update-index", "--chmod=+x", "clusters/future/indexed.yaml"],
            cwd=self.checkout,
            check=True,
            timeout=5,
        )
        (indexed.parent / "link.yaml").symlink_to(indexed)
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        for name in ("direct.yaml", "indexed.yaml", "link.yaml"):
            self.assertIn(f"{name}: clusters/ is declarative", result.stderr)

    def test_native_data_and_container_commands_survive_but_host_hooks_fail(self) -> None:
        for name, body in {
            "profile.yml": "version: 1\n",
            "jobs.yaml": "---\nkind: Job\nspec: {command: [nslookup, example]}\n---\nkind: Pod\n",
            "schema.json": '{"type":"object","properties":{"command":{"type":"string"}}}',
            ".terraform.lock.hcl": 'provider "registry.example/a/b" {}',
            "main.tf": 'resource "kind_cluster" "baseline" {}',
            "substrate.tftest.hcl": 'run "fixture" { command = plan }',
            "target.auto.tfvars": 'cluster_name = "sandbox"',
            "tool.sha256": "a" * 64 + "  tool.zip\n",
        }.items():
            self.write("future/" + name, body)
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 0, result.stderr)
        invalid = {
            "script.yaml": "#!/bin/sh\ntouch private-marker\n",
            "broken.json": "private-marker",
            "task.yaml": "touch private-marker\n",
            "hidden.tf": 'resource "x" "y" { provisioner "local-exec" { command = "private-marker" } }',
            "hook.tofu": 'provisioner "remote-exec" {}',
            "exec.tf.json": '{"data":{"external":{"foo":{"program":["private-marker"]}}}}',
            "run.hcl": 'data "external" "program" {}',
            "Taskfile.yml": "version: 3\ntasks: {run: {cmds: [private-marker]}}\n",
            "task.sha256": "touch private-marker",
        }
        for name, body in invalid.items():
            self.write("future/" + name, body)
        result = self.harness("check", "script-sprawl")
        self.assertEqual(result.returncode, 1, result.stderr)
        for name in invalid:
            self.assertIn(f"{name}: clusters/ is declarative", result.stderr)
        self.assertNotIn("private-marker", result.stdout + result.stderr)
        self.assertFalse((self.checkout / "private-marker").exists())
