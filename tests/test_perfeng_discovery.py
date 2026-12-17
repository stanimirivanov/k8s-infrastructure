"""Replay Perfeng's selected archive entry point from an unrelated directory."""

import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
INSPECT = "docker context inspect --format {{json .Endpoints.docker.Host}}"
INVENTORY = "kind get clusters"
LOCAL = '"unix:///var/run/docker.sock"'
CLIENT = "kubectl version --client"


class DiscoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.log = self.root / "calls"
        self.config = self.root / ".local/perfeng-local.kubeconfig"
        for name in ("docker", "kind", "kubectl"):
            tool = self.root / name
            tool.write_text("""#!/bin/sh
cmd="${0##*/} $*"
echo "$cmd" >> calls
case "$cmd" in
  'kind version') echo 'kind v0.31.0' ;;
  'docker context inspect '*)
    if [ -f switched ]; then echo '"ssh://remote"'; else echo "$ENDPOINT"; fi ;;
  'kind get clusters') if [ ! -f fresh ]; then echo perfeng-local; : > switched; fi ;;
  'kubectl version --client')
    [ ! -e .local ] || exit 98
    [ ! -f broken ] || exit 1
    echo 'Client Version: v1.35.0' ;;
  'docker info') exit 0 ;;
  'kind create cluster --name perfeng-local '*)
    [ -f .local/perfeng-local.kubeconfig ] || exit 97
    echo 'clusters: [{name: local}]' > .local/perfeng-local.kubeconfig ;;
  'kubectl --kubeconfig '*' --context kind-perfeng-local wait '*) exit 0 ;;
  'kind get kubeconfig --name perfeng-local') echo 'clusters: [{name: local}]' ;;
  'kind delete cluster --name perfeng-local '*) exit 0 ;;
  *) exit 99 ;;
esac
""")
            tool.chmod(0o700)

    def invoke(self, action: str, *flags: str, endpoint: str = '"ssh://remote"') -> int:
        self.log.write_text("")
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); "
                "runpy.run_module('scripts.local_kind',run_name='__main__')",
                str(ROOT),
                action,
                "--state-root",
                str(self.root),
                *flags,
            ],
            cwd=self.root,
            env={"PATH": str(self.root), "ENDPOINT": endpoint},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.stderr, "")
        self.output = result.stdout
        return result.returncode

    def test_remote_context_stops_every_action_before_inventory(self) -> None:
        for action in ("up", "ensure", "health", "down"):
            with self.subTest(action=action):
                flags = ["--confirm-delete", "perfeng-local"] if action == "down" else []
                self.assertEqual(self.invoke(action, "--execute", *flags), 1)
                before = [] if action == "ensure" else ["kind version"]
                self.assertEqual(self.log.read_text().splitlines(), [*before, INSPECT])
                self.assertFalse(self.config.parent.exists())

    def test_local_down_checks_identity_then_deletes(self) -> None:
        self.config.parent.mkdir()
        self.config.write_text("clusters: [{name: local}]")
        self.assertEqual(
            self.invoke(
                "down",
                "--execute",
                "--confirm-delete",
                "perfeng-local",
                endpoint=LOCAL,
            ),
            0,
        )
        self.assertEqual(
            self.log.read_text().splitlines(),
            [
                "kind version",
                INSPECT,
                INVENTORY,
                "kind get kubeconfig --name perfeng-local",
                f"kind delete cluster --name perfeng-local --kubeconfig {self.config}",
            ],
        )
        self.assertFalse(self.config.exists())

    def test_ensure_rechecks_before_health_inventory(self) -> None:
        self.config.parent.mkdir()
        self.config.write_text("owned")
        self.assertEqual(self.invoke("ensure", "--execute", endpoint=LOCAL), 1)
        self.assertEqual(
            self.log.read_text().splitlines(), [INSPECT, INVENTORY, "kind version", INSPECT]
        )
        self.assertEqual(self.config.read_text(), "owned")

    def test_preview_never_probes_docker_or_kind(self) -> None:
        for action in ("up", "ensure", "health", "down"):
            with self.subTest(action=action):
                self.assertEqual(self.invoke(action), 0)
                self.assertEqual(self.log.read_text(), "")
                self.assertFalse(self.config.parent.exists())

    def assert_missing_client(self, action: str) -> None:
        (self.root / "fresh").touch()
        (self.root / "kubectl").unlink()
        self.assertEqual(self.invoke(action, "--execute", endpoint=LOCAL), 1)
        self.assertFalse(self.config.parent.exists())
        self.assertNotIn("kind create", self.log.read_text())
        self.assertIn("Install kubectl", self.output)
        self.assertIn("PATH", self.output)

    def test_up_requires_kubectl_before_reservation(self) -> None:
        self.assert_missing_client("up")

    def test_fresh_ensure_requires_kubectl_before_reservation(self) -> None:
        self.assert_missing_client("ensure")

    def test_broken_client_reports_local_remedy_before_creation(self) -> None:
        (self.root / "fresh").touch()
        (self.root / "broken").touch()
        self.assertEqual(self.invoke("up", "--execute", endpoint=LOCAL), 1)
        self.assertEqual(self.log.read_text().splitlines()[-1], CLIENT)
        self.assertFalse(self.config.parent.exists())
        self.assertIn("kubectl version --client", self.output)
        self.assertNotIn("inspect the local cluster", self.output)

    def test_fresh_ensure_checks_client_before_reserving_then_waits(self) -> None:
        (self.root / "fresh").touch()
        self.assertEqual(self.invoke("ensure", "--execute", endpoint=LOCAL), 0, self.output)
        calls = self.log.read_text().splitlines()
        self.assertEqual(
            calls[:7],
            [INSPECT, INVENTORY, "kind version", INSPECT, INVENTORY, CLIENT, "docker info"],
        )
        self.assertTrue(calls[7].startswith("kind create cluster --name perfeng-local "))
        self.assertEqual(calls[8], "kind get kubeconfig --name perfeng-local")
        self.assertIn(
            f"kubectl --kubeconfig {self.config} --context kind-perfeng-local wait ", calls[9]
        )
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
