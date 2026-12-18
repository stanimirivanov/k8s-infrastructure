"""Match every active Just route to the registered Bash command and arguments."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
MODULE = Path("clusters/local-kind/registered-kind")
JUST = os.environ.get("KIND_TEST_JUST")


@unittest.skipUnless(JUST, "set KIND_TEST_JUST to the pinned Linux AMD64 just binary")
class RegisteredRoutes(unittest.TestCase):
    def test_registered_routes(self) -> None:
        metadata = json.loads(
            subprocess.check_output(
                [JUST or "just", "--dump", "--dump-format", "json"], cwd=ROOT, timeout=5
            )
        )
        recipes = {
            name
            for name, recipe in metadata["modules"]["kind"]["recipes"].items()
            if not recipe["private"]
        }
        aliases = metadata["aliases"]
        self.assertEqual(
            recipes - aliases.keys(), {"qualify-baseline", "collect-audit", "delegation"}
        )
        self.assertTrue(aliases.keys() <= recipes)
        help_text = subprocess.check_output(
            ["bash", ROOT / MODULE / "run.sh", "--help"], text=True, timeout=5
        )
        commands = help_text.split("Commands\n", 1)[1].split("\n\n", 1)[0].splitlines()
        self.assertEqual({line.split()[0] for line in commands}, set(recipes))
        proposal = next((ROOT / "docs/decisions").glob("0014-*.md")).read_text()
        for name in ("plan", "apply", "verify"):
            parameters = metadata["modules"]["kind"]["recipes"][name]["parameters"]
            signature = " ".join([name, *(param["name"] for param in parameters)])
            self.assertIn(f"`just kind {signature}`", proposal)
            self.assertIn(signature.replace("ABSOLUTE_PLAN_PATH", "PLAN"), map(str.strip, commands))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / MODULE).mkdir(parents=True)
            for path in ("justfile", MODULE / "mod.just", MODULE / "adapter.just"):
                shutil.copyfile(ROOT / path, root / path)
            # Replace only the launcher. No registration or live tool can run.
            (root / MODULE / "run.sh").write_text("""printf '%s\\n' "$@"
exit 17
""")
            for refused in (["plan"], ["kind", "plan", "only-target"], ["kind", "plna"]):
                result = subprocess.run(
                    [JUST or "just", *refused],
                    cwd=root,
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                self.assertNotIn(result.returncode, (0, 17))
                self.assertEqual(result.stdout, b"")
            for line in commands:
                command, *params = line.split()
                args = [f"value {i}" for i in range(len(params))]
                if command == "delegation":
                    args[1 if len(args) == 3 else 2] = "refresh" if len(args) == 3 else "health"
                routes = [["kind", command]]
                if command in aliases:
                    self.assertEqual(aliases[command]["target"], command)
                    routes.append([command])
                for route in routes:
                    with self.subTest(route=route, args=args):
                        result = subprocess.run(
                            [JUST or "just", *route, *args],
                            cwd=root,
                            text=True,
                            capture_output=True,
                            timeout=5,
                            check=False,
                        )
                        self.assertEqual(result.returncode, 17, result.stderr)
                        self.assertEqual(result.stdout.rstrip().splitlines(), [command, *args])
