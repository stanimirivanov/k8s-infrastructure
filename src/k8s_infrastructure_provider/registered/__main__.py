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
from ._bootstrap import reconcile
from ._create import RepeatStatus, create_plan, database_precondition, saved_operation
from ._destroy import destroy, plan_destroy
from ._files import Refusal, mapping, read_receipt, write_receipt
from ._identity import managed
from ._plans import Plan, approval, load, operation, prepare_root, select
from ._policy import encoded
from ._registry import Registry, _location, register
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
        case "plan-destroy", (target, environment):
            return bytes(plan_destroy(provider, target, Path(environment))) + b"\n"
        case "destroy", (target, file, sha, name, time):
            return bytes(destroy(provider, target, file, (sha, name, time))) + b"\n"
        case "apply", (target, file, sha, name, time):
            return saved_operation(provider, target, file, (sha, name, time)).encode()
        case "verify", (target, file):
            return saved_operation(provider, target, file).encode()
        case _:
            return _bridge(provider, action, *args)


def _bridge(provider: Path, action: str, *args: str) -> bytes:
    match action, args:
        case "bootstrap", (revision, folder, home):
            selection = select(provider, mapping(sys.stdin.buffer.read()), revision)
            return bytes(reconcile(selection, Path(folder), Path(home))) + b"\n"
        case "root", (target,):
            prepare_root(_location(target) / ".plans" / target)
        case "approval", (name, time):
            approval(name, time)
        case "load-plan", (file,):
            plan = load(provider, mapping(sys.stdin.buffer.read()), file, None)
            return plan.selected.revision.encode() + b"\n"
        case "database", (revision,):
            database_precondition(select(provider, mapping(sys.stdin.buffer.read()), revision))
        case "operation", (folder, revision, sha):
            plan = Plan(select(provider, mapping(sys.stdin.buffer.read()), revision), Path(folder))
            return encoded(operation(plan, sha))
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
