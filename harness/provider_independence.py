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
_FIXTURE_VARIABLES = (
    "KIND_BASELINE_ARGO_INSTALL",
    "KIND_BASELINE_KUBECTL",
    "KIND_TEST_JUST",
    "KIND_TEST_LEGACY_JUSTFILE",
    "KIND_TEST_PRE_EXTRACTION_CHECKOUT",
    "KIND_TEST_QUALIFIED_CHECKOUT",
)
_SOURCE_LIST_LIMIT = 1024 * 1024
_ASSET_SOURCES = ("src/__init__.py", "src/k8s_infrastructure_provider")


def _git_environment(home: Path) -> dict[str, str]:
    env = {key: os.environ[key] for key in ("LANG", "LC_ALL", "LC_CTYPE") if key in os.environ}
    env.update(
        PATH=os.environ.get("PATH", os.defpath),
        HOME=str(home),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_ATTR_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
    )
    return env


def _literal_module_loads(nodes: list[ast.AST], package: str) -> Iterator[tuple[int, str]]:
    namespace_loaders: dict[str, str] = {}
    named_loaders = {"__import__": "__import__"}
    loaders = {"importlib": "import_module", "builtins": "__import__"}
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                module = alias.name if alias.asname else alias.name.split(".")[0]
                if module in loaders:
                    namespace_loaders[alias.asname or module] = loaders[module]
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module in loaders:
            for alias in node.names:
                if alias.name == loaders[node.module]:
                    named_loaders[alias.asname or alias.name] = alias.name

    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        match node.func:
            case ast.Name(id=name):
                loader = named_loaders.get(name)
            case ast.Attribute(value=ast.Name(id=namespace), attr=attribute):
                loader = namespace_loaders.get(namespace)
                if loader != attribute:
                    continue
            case _:
                continue
        if loader is None:
            continue
        keywords = {kw.arg: kw.value for kw in node.keywords}
        name_arg = node.args[0] if node.args else keywords.get("name")
        if not isinstance(name_arg, ast.Constant) or not isinstance(name_arg.value, str):
            continue
        module = name_arg.value
        if loader == "import_module" and module.startswith("."):
            package_arg = node.args[1] if len(node.args) > 1 else keywords.get("package")
            match package_arg:
                case ast.Name(id="__package__"):
                    anchor = package
                case ast.Constant(value=str() as anchor):
                    pass
                case _:
                    continue
            try:
                module = resolve_name(module, anchor)
            except ImportError:
                continue
        yield node.lineno, module
        if loader == "__import__":
            fromlist = node.args[3] if len(node.args) > 3 else keywords.get("fromlist")
            if isinstance(fromlist, ast.List | ast.Tuple):
                for item in fromlist.elts:
                    if isinstance(item, ast.Constant) and isinstance(item.value, str):
                        yield node.lineno, f"{module}.{item.value}"


def _import_names(tree: ast.AST, package: str) -> Iterator[tuple[int, str]]:
    nodes = list(ast.walk(tree))
    for node in nodes:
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
    yield from _literal_module_loads(nodes, package)


def _check_imports(root: Path, adapters: Set[str]) -> bool:
    adapter_modules = {path.removesuffix(".py").replace("/", ".") for path in adapters}
    forbidden = {"harness", *adapter_modules}
    failed = False
    sources = [
        source for directory in ("scripts", "tests") for source in (root / directory).rglob("*.py")
    ]
    for name in _ASSET_SOURCES:
        path = root / name
        sources.extend(path.rglob("*.py") if path.is_dir() else [path] if path.is_file() else [])
    for source in sorted(sources):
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


def _source_digest(source: Path, env: dict[str, str]) -> tuple[int, bytes]:
    result = run_tool(
        [*_PYTHON, "-m", "scripts.minimal_bootstrap", "source-digest"],
        source,
        timeout=30,
        env=env,
    )
    write_diagnostics(result.stderr, sys.stderr)
    status = result.returncode
    if status:
        write_diagnostics(result.stdout, sys.stdout)
        print(f"Provider source-digest exited with status {status}.", file=sys.stderr)
        return (status if status > 0 else 128 - status), b""
    digest = result.stdout.removesuffix(b"\n")
    if not re.fullmatch(rb"sha256:[a-f0-9]{64}", digest):
        print("Provider source-digest did not return one SHA-256.", file=sys.stderr)
        return 1, b""
    return 0, digest


def _verify_archive(source: Path, adapters: Set[str], git_env: dict[str, str]) -> int:
    if not _check_imports(source, adapters):
        return 1
    harness = source / "harness"
    if not harness.is_dir():
        print("incomplete: the full archive must contain harness/", file=sys.stderr)
        return 2

    env = git_env | {key: os.environ[key] for key in _FIXTURE_VARIABLES if key in os.environ}
    env.update(
        DOCKER_HOST=f"unix://{source.parent / 'no-docker.sock'}",
        KUBECONFIG=str(source.parent / "no-kubeconfig"),
        PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    status, full_digest = _source_digest(source, env)
    if status:
        return status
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
    status, stripped_digest = _source_digest(source, env)
    if status:
        return status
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


def _check_committed_sources(
    root: Path, source: Path, revision: str, git_env: dict[str, str]
) -> int:
    tree = run_tool(
        [
            "git",
            "ls-tree",
            "-rz",
            "--name-only",
            revision,
            "--",
            "scripts",
            "tests",
            *_ASSET_SOURCES,
        ],
        root,
        timeout=30,
        stdout_limit=_SOURCE_LIST_LIMIT,
        env=git_env,
    )
    if tree.returncode or len(tree.stdout) > _SOURCE_LIST_LIMIT:
        write_diagnostics(tree.stderr, sys.stderr)
        print("incomplete: could not enumerate committed provider and test paths", file=sys.stderr)
        return 2
    missing = [
        os.fsdecode(path)
        for path in tree.stdout.split(b"\0")
        if (path.endswith(b".py") or path.startswith(b"src/"))
        and not (source / os.fsdecode(path)).is_file()
    ]
    for path in missing:
        kind = "Python source" if path.endswith(".py") else "provider data"
        print(f"{path}: committed {kind} missing from archive", file=sys.stderr)
    return int(bool(missing))


def verify(root: Path, adapters: Set[str]) -> int:
    """Check provider independence at the checkout's committed revision.

    Return 0 for success, 1 for a violation, 2 if the archive cannot
    be prepared, or the failed provider command's exit status. The
    adapters are compatibility entries validated by the manifest.
    """
    if not (root / ".git").exists():
        print("incomplete: provider independence requires a Git checkout", file=sys.stderr)
        return 2
    try:
        with TemporaryDirectory(prefix="provider-independence-") as temporary:
            scratch = Path(temporary)
            home = scratch / "home"
            home.mkdir()
            git_env = _git_environment(home)
            head = run_tool(["git", "rev-parse", "--verify", "HEAD"], root, timeout=10, env=git_env)
            revision = head.stdout.rstrip(b"\n")
            if head.returncode or not re.fullmatch(rb"(?:[a-f0-9]{40}|[a-f0-9]{64})", revision):
                write_diagnostics(head.stderr, sys.stderr)
                print("incomplete: Git could not resolve HEAD", file=sys.stderr)
                return 2
            commit = revision.decode("ascii")
            archive_path = scratch / "source.tar"
            archive = run_tool(
                ["git", "archive", "--format=tar", f"--output={archive_path}", commit],
                root,
                timeout=30,
                env=git_env,
            )
            if archive.returncode:
                write_diagnostics(archive.stderr, sys.stderr)
                print("incomplete: Git could not archive HEAD", file=sys.stderr)
                return 2
            source = scratch / "source"
            source.mkdir()
            with tarfile.open(archive_path) as source_archive:
                source_archive.extractall(source, filter="data")
            status = _check_committed_sources(root, source, commit, git_env)
            return status or _verify_archive(source, adapters, git_env)
    except (OSError, subprocess.TimeoutExpired, tarfile.TarError) as error:
        print(f"incomplete: {error}", file=sys.stderr)
        return 2
