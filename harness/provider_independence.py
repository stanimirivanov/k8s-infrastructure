"""Verify the provider's dependency boundary in a source archive."""

import ast
import os
import re
import shutil
import subprocess
import sys
import tarfile
from collections.abc import Iterator, Set
from importlib.util import resolve_name
from pathlib import Path
from tempfile import TemporaryDirectory

from .native import run_tool, write_diagnostics

_PYTHON = (sys.executable, "-E", "-s", "-B")


def _import_names(tree: ast.AST, package: str) -> Iterator[tuple[int, str]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                try:
                    module = resolve_name("." * node.level + module, package)
                except ImportError:
                    continue
            for alias in node.names:
                yield node.lineno, f"{module}.{alias.name}"


def _check_imports(root: Path, adapters: Set[str]) -> bool:
    adapter_modules = {path.removesuffix(".py").replace("/", ".") for path in adapters}
    forbidden = {"harness", *adapter_modules}
    failed = False
    for directory in ("scripts", "tests"):
        for source in sorted((root / directory).rglob("*.py")):
            relative = source.relative_to(root)
            if relative.as_posix() in adapters:
                continue
            try:
                tree = ast.parse(source.read_bytes(), filename=relative.as_posix())
            except SyntaxError as error:
                print(f"{relative}:{error.lineno}: {error.msg}", file=sys.stderr)
                failed = True
                continue
            package = ".".join(relative.parent.parts)
            for line, module in _import_names(tree, package):
                if any(module == name or module.startswith(name + ".") for name in forbidden):
                    print(
                        f"{relative}:{line}: forbidden provider import {module}",
                        file=sys.stderr,
                    )
                    failed = True
    return not failed


def _source_digest(source: Path, env: dict[str, str]) -> bytes | None:
    result = run_tool(
        [*_PYTHON, "-m", "scripts.minimal_bootstrap", "source-digest"],
        source,
        timeout=30,
        env=env,
    )
    write_diagnostics(result.stderr, sys.stderr)
    digest = result.stdout.strip()
    if result.returncode or not re.fullmatch(rb"[a-f0-9]{64}", digest):
        print("Provider source-digest did not return one SHA-256.", file=sys.stderr)
        return None
    return digest


def _verify_archive(source: Path, adapters: Set[str]) -> int:
    if not _check_imports(source, adapters):
        return 1
    harness = source / "harness"
    if not harness.is_dir():
        print("incomplete: the full archive must contain harness/", file=sys.stderr)
        return 2

    env = os.environ.copy()
    env["DOCKER_HOST"] = f"unix://{source.parent / 'no-docker.sock'}"
    env["KUBECONFIG"] = str(source.parent / "no-kubeconfig")
    env.pop("DOCKER_CONTEXT", None)
    full_digest = _source_digest(source, env)
    if full_digest is None:
        return 1
    shutil.rmtree(harness)
    probe = run_tool(
        [
            *_PYTHON,
            "-c",
            "from importlib.util import find_spec; raise SystemExit(find_spec('harness') is not None)",
        ],
        source,
        timeout=10,
        env=env,
    )
    if probe.returncode:
        write_diagnostics(probe.stderr, sys.stderr)
        print("The stripped archive could not verify that harness is absent.", file=sys.stderr)
        return 1
    stripped_digest = _source_digest(source, env)
    if stripped_digest is None:
        return 1
    if full_digest != stripped_digest:
        print("Provider source digest changed after removing harness/.", file=sys.stderr)
        return 1
    print(f"Provider source digest matches in both archives. {full_digest.decode()}", flush=True)

    result = run_tool(
        [*_PYTHON, "-m", "unittest", "discover", "-s", "tests"],
        source,
        timeout=300,
        env=env,
    )
    write_diagnostics(result.stdout, sys.stdout)
    write_diagnostics(result.stderr, sys.stderr)
    if result.returncode:
        return result.returncode if result.returncode > 0 else 128 - result.returncode
    if not re.search(rb"(?m)^Ran [1-9][0-9]* tests? in ", result.stderr):
        print("Native provider discovery must run at least one test.", file=sys.stderr)
        return 1
    return 0


def verify(root: Path, adapters: Set[str]) -> int:
    """Check provider independence at the checkout's committed revision.

    Return 0 for success, 1 for a violation, or 2 if the archive
    cannot be prepared. The supplied adapters are compatibility
    entry points already validated by the harness manifest.
    """
    if not (root / ".git").exists():
        print("incomplete: provider independence requires a Git checkout", file=sys.stderr)
        return 2
    try:
        with TemporaryDirectory(prefix="provider-independence-") as temporary:
            scratch = Path(temporary)
            archive_path = scratch / "source.tar"
            archive = run_tool(
                ["git", "archive", "--format=tar", f"--output={archive_path}", "HEAD"],
                root,
                timeout=30,
            )
            if archive.returncode:
                write_diagnostics(archive.stderr, sys.stderr)
                print("incomplete: Git could not archive HEAD", file=sys.stderr)
                return 2
            source = scratch / "source"
            source.mkdir()
            with tarfile.open(archive_path) as source_archive:
                source_archive.extractall(source, filter="data")
            return _verify_archive(source, adapters)
    except (OSError, subprocess.TimeoutExpired, tarfile.TarError) as error:
        print(f"incomplete: {error}", file=sys.stderr)
        return 2
