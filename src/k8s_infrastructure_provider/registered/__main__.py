"""Adapt the remaining locked Bash lifecycle to the selected checkout."""

import subprocess  # noqa: S404  Translate bounded adapter errors without logging argv.
import sys
from pathlib import Path

from ..declarations import (  # noqa: TID252  Bind to the selected source tree.
    DeclarationError,
    validate_declaration,
)
from ._files import Refusal, mapping, read_receipt, write_receipt
from ._policy import config_identity, encoded
from ._registry import Registry, paths, register
from ._review import clean_revision, live_uid, observe_daemon, reviewed


def _dispatch(provider: Path, action: str, *args: str) -> bytes:
    match action, args:
        case "register", (target, environment, candidate):
            return bytes(register(provider, target, Path(environment), Path(candidate))) + b"\n"
        case "review", (environment, revision, name, target):
            return encoded(reviewed(provider, Path(environment), revision, name, target))
        case "validate", (schema,):
            return validate_declaration(sys.stdin.buffer.read(), schema=Path(schema))
        case "config", (context,):
            return encoded(config_identity(mapping(sys.stdin.buffer.read()), context))
        case "uid", (config, context, home, expected):
            return live_uid(Path(config), context, Path(home), expected=expected).encode() + b"\n"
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
        case "paths", ():
            return b"".join(
                bytes(path) + b"\n" for path in sorted(paths(mapping(sys.stdin.buffer.read())))
            )
        case _:
            raise Refusal("Unsupported registered operation.")


def main(argv: list[str]) -> int:
    """Emit only reviewed diagnostics or the requested private result."""
    try:
        sys.stdout.buffer.write(_dispatch(Path(argv[0]), *argv[1:]))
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
    sys.exit(main(sys.argv[1:]))
