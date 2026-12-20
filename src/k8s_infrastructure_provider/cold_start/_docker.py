"""Pinned kind v0.31 Docker adapter: inspect enforced caps before the first start.

This is a private operation-scoped executable, not a generic Docker replacement.
A protocol change fails closed. Journals precede start and survive every failure.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess  # noqa: S404  Native kind and Docker commands only.
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..bounded_docker import (  # noqa: TID252  Use the selected archive.
    compat,
    create_node,
)
from ..isolated import Profiles, Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ._foundation import Foundation
from ._types import Document

read_bounded = isolated.read_bounded
MINIMAL_PROFILE = isolated.MINIMAL_PROFILE
INSPECT = compat.INSPECT
node_arguments = compat.node_arguments
write_receipt = compat.write_receipt


def read_journals(directory: Path) -> list[Document]:
    return [json.loads(read_bounded(path)) for path in sorted(directory.glob("*-local-*.json"))]


def recorded_id(reference: str, selection: Document) -> str:
    for entry in read_journals(Path(selection["journalDirectory"])):
        if (
            reference in {entry.get("name"), entry.get("id")}
            and entry.get("nonce") == selection["nonce"]
            and entry.get("target") == selection["target"]
            and entry.get("phase") == "started"
            and re.fullmatch(r"[a-f0-9]{64}", entry.get("id", ""))
        ):
            return str(entry["id"])
    raise ValueError("Command does not address a started immutable owned node")


def forward(args: list[str], selection: Document) -> list[str]:
    """Delegate only bounded creation's observations and owned in-node bootstrap."""
    if not args:
        raise ValueError("Missing Docker operation")
    if args == ["-v"]:
        return args
    operation = args[0]
    if operation in {"info", "version", "ps", "inspect"}:
        return args
    if operation == "image" and len(args) > 2 and args[1] == "inspect":
        return args
    if args == ["network", "ls", "--filter=name=^kind$", "--format={{.ID}}"]:
        return args
    if args[:2] == ["network", "inspect"] and args[-1] == "kind":
        return args
    # Require an existing kind bridge: network lifecycle is a separate operation.
    # This avoids an unowned shared network mutation during a partial node create.
    if operation in {"exec", "logs"}:
        return _owned_command(args, selection)
    if operation == "cp" and len(args) == 3:
        return _copy(args, selection)
    raise ValueError("Unsupported Docker operation; no unbounded fallback")


def _copy(args: list[str], selection: Document) -> list[str]:
    result = list(args)
    found = 0
    for index in (1, 2):
        if ":" in args[index]:
            reference, path = args[index].split(":", 1)
            result[index] = f"{recorded_id(reference, selection)}:{path}"
            found += 1
    if found == 1:
        return result
    raise ValueError("Unsupported Docker operation; no unbounded fallback")


@dataclass
class DockerAdapter:
    """Prepare a private launcher and constrain kind's Docker protocol."""

    profiles: Profiles
    foundation: Foundation

    def policy(self, target: Target, nonce: str, journal_dir: Path) -> dict[str, Any]:
        if target.profile != MINIMAL_PROFILE:
            raise ValueError("Bounded adapter requires minimal-demo")
        profile = self.profiles.load_profile(name=target.profile)
        return {
            "version": 1,
            "target": target.name,
            "context": target.docker_context,
            "image": profile["nodeImage"],
            "nonce": nonce,
            "journalDirectory": str(journal_dir.resolve()),
            **({"httpsPort": target.https_port} if target.https_port is not None else {}),
            "nodes": {
                f"{target.name}-{role}": {"role": role, **budget}
                for role, budget in profile["nodes"].items()
            },
        }

    def intercept(
        self, args: list[str], selection: Document, invoke: Callable[[list[str]], str]
    ) -> str:
        container_id = create_node(args, selection, invoke)
        if "httpsPort" in selection and args[2] == selection["target"] + "-control-plane":
            # kind waits for this intercepted run to return before invoking kubeadm.
            with failure.phase("bounded-foundation", "dependency-failure"):
                self.foundation.prepare_control_plane(container_id, invoke)
        return container_id + "\n"

    def prepare(self, target: Target, nonce: str, directory: Path) -> dict[str, str]:
        """Reserve a private adapter and immutable policy; never install a global shim."""
        if directory.is_symlink() or directory.parent.resolve() != directory.parent:
            raise ValueError("Redirected bounded adapter directory")
        real = shutil.which("docker")
        if real is None:
            raise ValueError("Docker executable is unavailable")
        real = str(Path(real).resolve(strict=True))
        directory.mkdir(mode=0o700)
        path = directory / "policy.json"
        write_receipt(path, self.policy(target, nonce, directory), exclusive=True)
        wrapper = directory / "docker"
        # The source checkout and interpreter remain pinned to this operation. No shell
        # interpolation is used for paths, context values or provider arguments.
        wrapper.write_text(
            f"#!{sys.executable} -I\nimport sys\nsys.path.insert(0, {str(self.profiles.root)!r})\n"
            "from scripts.bounded_docker import main\nraise SystemExit(main())\n",
            encoding="utf-8",
        )
        wrapper.chmod(0o700)
        return {
            "PATH": str(directory) + os.pathsep + os.environ.get("PATH", ""),
            "BOUNDED_DOCKER_POLICY": str(path),
            "BOUNDED_DOCKER_REAL": real,
        }

    def main(self) -> int:
        selection = None
        try:
            path = Path(os.environ["BOUNDED_DOCKER_POLICY"])
            selection = json.loads(read_bounded(path))
            real = os.environ["BOUNDED_DOCKER_REAL"]
            if not Path(real).is_absolute() or Path(real).resolve() == Path(sys.argv[0]).resolve():
                raise ValueError("Invalid real Docker executable")
            environment = dict(os.environ)
            for key in ("DOCKER_HOST", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
                environment.pop(key, None)
            environment["DOCKER_CONTEXT"] = selection["context"]
            args = sys.argv[1:]
            if args[:1] == ["run"]:

                def invoke(command: list[str]) -> str:
                    process = subprocess.run(  # noqa: S603  Absolute Docker executable and checked argv.
                        [real, *command],
                        env=environment,
                        capture_output=True,
                        timeout=120,
                        check=True,
                    )
                    return process.stdout.decode("utf-8")

                sys.stdout.write(self.intercept(args, selection, invoke))
                return 0
            with failure.phase("adapter-protocol", "unsupported-capability"):
                command = forward(args, selection)
            os.execve(real, [real, *command], environment)  # noqa: S606  Preserve native Docker streams.
        except Exception as error:  # noqa: BLE001  Keep private provider output out of failure receipts.
            safe = failure.evidence(error, "adapter-initialization")
            if selection is not None:
                try:
                    write_receipt(
                        Path(selection["journalDirectory"])
                        / f"failure-{os.getpid()}-{time.time_ns()}.json",
                        {
                            "target": selection["target"],
                            "nonce": selection["nonce"],
                            "failure": safe,
                        },
                        exclusive=True,
                    )
                except (OSError, ValueError):
                    safe = {**safe, "journalWriteFailed": True}
            sys.stderr.write(json.dumps({"failure": safe}) + "\n")
            return 1
        return 1


def _owned_command(args: list[str], selection: Document) -> list[str]:
    operation = args[0]
    index = 1
    flags = (
        {"-i", "-t", "-it", "--privileged"}
        if operation == "exec"
        else {"-f", "--follow", "--timestamps"}
    )
    while index < len(args):
        if args[index] in flags:
            index += 1
        elif operation == "exec" and args[index] == "-e":
            if index + 1 >= len(args) or not re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_]*=.*", args[index + 1], re.DOTALL
            ):
                raise ValueError("Unsupported node exec environment")
            index += 2
        else:
            break
    if index >= len(args):
        raise ValueError("Missing owned node reference")
    return [*args[:index], recorded_id(args[index], selection), *args[index + 1 :]]
