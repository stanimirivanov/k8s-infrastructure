"""Replay Perfeng's selected archive entry point from an unrelated directory."""

import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
INSPECT = "docker context inspect --format {{json .Endpoints.docker.Host}}"
INVENTORY = "kind get clusters"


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
  'kind get clusters') echo perfeng-local; : > switched ;;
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
                endpoint='"unix:///var/run/docker.sock"',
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
        self.assertEqual(
            self.invoke("ensure", "--execute", endpoint='"unix:///var/run/docker.sock"'), 1
        )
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
