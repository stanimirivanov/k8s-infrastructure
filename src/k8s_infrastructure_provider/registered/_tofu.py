"""Run native OpenTofu in an isolated runtime and qualify its saved-plan archive."""

import json
import os
import subprocess  # noqa: S404  Translate process status without logging command details.
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from ..runtime import checked_output  # noqa: TID252  Use the selected provider runner.
from ._files import Refusal, mapping, occupied, private
from ._plan_policy import Record, backend, require, topology, version
from ._plans import Plan

_MEMBERS = [
    ".terraform.lock.hcl",
    "tfconfig/m-/main.tf",
    "tfconfig/modules.json",
    "tfplan",
    "tfschemas",
    "tfstate",
    "tfstate-prev",
]


def archive(plan: Plan) -> None:
    """Compare only metadata absent from the qualified public show format."""
    try:
        with ZipFile(plan.file) as saved:
            require(
                sorted(saved.namelist()) == _MEMBERS,
                "The saved plan archive has unexpected or duplicate members.",
            )
            for name in _MEMBERS[:3]:
                require(saved.getinfo(name).file_size <= 16777216, "Oversized saved module.")
            require(
                saved.read(_MEMBERS[1]) == (plan.folder / "main.tf").read_bytes(),
                "The embedded module differs from the staged and reviewed provider module.",
            )
            require(
                json.loads(saved.read(_MEMBERS[2])) == [{"Key": "", "Dir": "."}],
                "The saved plan archive does not contain a single root module.",
            )
            lock = (plan.folder / _MEMBERS[0]).read_bytes().splitlines(keepends=True)
            lock[0] = lock[0].replace(b'by "terraform init"', b'by "tofu init"')
            require(
                saved.read(_MEMBERS[0]) == b"".join(lock),
                "The embedded dependency lock differs from the reviewed provider lock.",
            )
    except (BadZipFile, RuntimeError):
        raise Refusal("Invalid saved plan archive.") from None


@dataclass(frozen=True)
class Native:
    """One bounded, isolated runtime per operation."""

    plan: Plan
    home: Path

    @property
    def state(self) -> Path:
        """Return the sole authorized backend."""
        return Path(self.plan.selected.row["state"])

    @property
    def env(self) -> dict[str, str]:
        """Do not inherit host credentials, CLI overrides or debug settings."""
        return {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "DOCKER_HOST": self.plan.selected.row["dockerHost"],
            "KIND_EXPERIMENTAL_PROVIDER": "docker",
        }

    def run(self, timeout: int, *args: str, log: str = "") -> bytes:
        """Keep native diagnostics private and backend traces in memory only."""
        env = self.env | {
            "TF_CLI_CONFIG_FILE": str(self.plan.folder / "opentofu.tfrc"),
            "TF_DATA_DIR": str(self.home),
            "TF_WORKSPACE": "default",
            "CHECKPOINT_DISABLE": "1",
        }
        trace = args[0] == "graph"
        if trace:
            env.update(TF_LOG="JSON", TF_LOG_PROVIDER="OFF")
        path = self.plan.folder / log if log else None
        if path:
            if not occupied(path):
                path.touch(mode=0o600, exist_ok=False)
            private(path)
        return checked_output(
            ["tofu", f"-chdir={self.plan.folder}", *args],
            self.home,
            env=env,
            timeout=timeout,
            limit=16777216,
            trace=trace,
            umask=0o077,
            log=path,
        )

    def initialize(self, *, saved: bool) -> None:
        """Install the locked provider without fetching modules or updating the lock."""
        version(mapping(self.run(15, "version", "-json")))
        if saved:
            archive(self.plan)
        self.run(
            120,
            "init",
            "-no-color",
            "-input=false",
            "-get=false",
            "-lockfile=readonly",
            f"-backend-config=path={self.state}",
            log="operation-init.log" if saved else "init.log",
        )

    def inspect(self, *, saved: bool) -> Record:
        """Read a single create action with the qualified public JSON interface."""
        try:
            return topology(
                mapping(self.run(60, "show", "-json", str(self.plan.file))),
                self.plan.inputs(),
                "create",
            )
        except (ValueError, subprocess.SubprocessError) as error:
            reason = (
                "OpenTofu did not save the expected bound baseline create plan."
                if saved
                else "The saved plan differs from the selected profile."
            )
            raise Refusal(reason + " Check OpenTofu 1.13.10 show format 1.2.") from error

    def freshness(self) -> None:
        """Ask OpenTofu to reject stale state before accepting backend trace evidence."""
        try:
            trace = self.run(60, "graph", "-no-color", f"-plan={self.plan.file}")
        except subprocess.SubprocessError:
            raise Refusal(
                "OpenTofu could not validate the saved backend and state. Check for a stale plan."
            ) from None
        backend(trace, str(self.state))
