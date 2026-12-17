"""Adapt the remaining locked Bash lifecycle to the selected checkout."""

import os
import signal
import subprocess  # noqa: S404  Translate bounded adapter errors without logging argv.
import sys
from pathlib import Path
from types import FrameType
from typing import Never

from ..declarations import (  # noqa: TID252  Bind to the selected source tree.
    DeclarationError,
    validate_declaration,
)
from ._create import RepeatStatus, create_plan, database_precondition, operation, saved_operation
from ._files import Refusal, mapping, read_receipt, write_receipt
from ._identity import absent, managed
from ._plan_policy import backend, topology, version
from ._plans import Plan, approval, load, select
from ._policy import encoded
from ._registry import Registry, register
from ._review import clean_revision, observe_daemon, reviewed


def _dispatch(provider: Path, action: str, *args: str) -> bytes:
    match action, args:
        case "register", (target, environment, candidate):
            return bytes(register(provider, target, Path(environment), Path(candidate))) + b"\n"
        case "review", (environment, revision, name, target):
            return encoded(reviewed(provider, Path(environment), revision, name, target))
        case "validate", (schema,):
            return validate_declaration(sys.stdin.buffer.read(), schema=Path(schema))
        case "managed", (home,):
            row = mapping(sys.stdin.buffer.read())
            if not row.get("kubeSystemUid"):
                raise Refusal("This operation requires a registered live kube-system UID.")
            managed(row, Path(home), row["kubeSystemUid"])
            return b""
        case "absent", (profile, reason):
            absent(mapping(sys.stdin.buffer.read()), profile, reason)
            return b""
        case "daemon", (host,):
            return observe_daemon(host).encode() + b"\n"
        case "revision", (environment,):
            return clean_revision(Path(environment)).encode() + b"\n"
        case _:
            return _records(provider, action, *args)


def _records(provider: Path, action: str, *args: str) -> bytes:
    match action, args:
        case "read", (path,):
            return encoded(read_receipt(Path(path)))
        case "write", (path,):
            write_receipt(Path(path), sys.stdin.buffer.read())
            return b""
        case "load", (root, environment, file, target):
            return encoded(
                Registry(Path(root), provider, Path(environment)).load(Path(file), target)
            )
        case "plan", (target, environment):
            return bytes(create_plan(provider, target, Path(environment))) + b"\n"
        case "apply", (target, file, sha, name, time):
            return saved_operation(provider, target, file, (sha, name, time)).encode()
        case "verify", (target, file):
            return saved_operation(provider, target, file).encode()
        case _:
            return _bridge(provider, action, *args)


def _bridge(provider: Path, action: str, *args: str) -> bytes:
    match action, args:
        case "approval", (name, time):
            approval(name, time)
        case "backend", (state,):
            backend(sys.stdin.buffer.read(16777217), state)
        case "version", ():
            version(mapping(sys.stdin.buffer.read(65536)))
        case "shape", (folder, intent):
            topology(
                mapping(sys.stdin.buffer.read(16777216)),
                read_receipt(Path(folder) / "target.auto.tfvars.json"),
                intent,
            )
        case "load-plan", (file, sha, intent):
            plan = load(provider, mapping(sys.stdin.buffer.read()), file, sha or None, intent)
            return encoded(read_receipt(plan.folder / "binding.json"))
        case "database", (revision,):
            database_precondition(select(provider, mapping(sys.stdin.buffer.read()), revision))
        case "stage" | "publish" | "operation", (folder, revision, value, intent):
            plan = Plan(
                select(provider, mapping(sys.stdin.buffer.read()), revision), Path(folder), intent
            )
            if action == "publish":
                return bytes(plan.publish()) + b"\n"
            if action == "operation":
                return encoded(operation(plan, value))
            plan.stage(value)
        case _:
            raise Refusal("Unsupported registered operation.")
    return b""


def _interrupt(number: int, frame: FrameType | None) -> Never:
    raise SystemExit(128 + number)


def main(argv: list[str]) -> int:
    """Emit only reviewed diagnostics or the requested private result."""
    try:
        sys.stdout.buffer.write(_dispatch(Path(argv[0]), *argv[1:]))
    except RepeatStatus as error:
        sys.stderr.write(f"{error}\n")
        return error.status
    except (Refusal, DeclarationError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        RecursionError,
        subprocess.SubprocessError,
    ):
        sys.stderr.write("Could not verify registered inputs or publish private evidence.\n")
        return 1
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, _interrupt)
    sys.exit(main(sys.argv[1:]))
