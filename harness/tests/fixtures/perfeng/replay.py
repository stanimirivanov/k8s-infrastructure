"""Stage the reviewed consumer without importing a live Perfeng checkout."""

import hashlib
import os
import subprocess
import sys
from contextlib import contextmanager
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from unittest.mock import patch

from harness.native import DIAGNOSTIC_LIMIT, run_tool

ROOT = Path(__file__).resolve().parents[4]
READER = Path(__file__).with_name("27a53f7.patch")
DIGEST = "f53168c1f320ea8995e592ef09b4d72d2f8ac66c438f50505a930d71c7176c5f"


def git(root: Path, *args: str, data: bytes = b"") -> bytes:
    """Keep local Git diagnostics and the caller's index out of the replay."""
    result = subprocess.run(
        ["git", *args], cwd=root, input=data, capture_output=True, timeout=30, check=False
    )
    if result.returncode:
        raise RuntimeError(f"incomplete Perfeng replay: Git {args[0]} failed in {root.name}")
    return result.stdout


def stage_reader(destination: Path, fixture: Path = READER) -> None:
    """Verify provenance before materializing any consumer code."""
    if not fixture.is_file() or fixture.is_symlink():
        raise RuntimeError("incomplete Perfeng replay: missing reviewed reader fixture")
    data = fixture.read_bytes()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise RuntimeError("incomplete Perfeng replay: reader fixture digest mismatch")
    destination.mkdir()
    git(destination, "apply", "--no-index", "-", data=data)
    try:
        yaml_version = version("PyYAML")
    except PackageNotFoundError:
        yaml_version = None
    if yaml_version != "6.0.3":
        raise RuntimeError("incomplete Perfeng replay: restore locked PyYAML 6.0.3")


@contextmanager
def consumer(scratch: Path):
    """Use only the staged reader and a noninteractive local Git environment."""
    env = {
        "HOME": str(scratch),
        "PATH": os.environ["PATH"],
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    package = "perfeng_27a53f7"
    with patch.dict(os.environ, env, clear=True):
        stage_reader(scratch / package)
        # Do not let a namespace package search fall through to installed code.
        (scratch / package / "__init__.py").touch()
        (scratch / package / "scripts/__init__.py").touch()
        sys.path.insert(0, str(scratch))
        try:
            release = import_module(f"{package}.scripts.infrastructure_release")
            runtime = import_module(f"{package}.scripts.infrastructure_runtime")
            yield release, runtime
        finally:
            sys.path.remove(str(scratch))
            for name in tuple(sys.modules):
                if name == package or name.startswith(package + "."):
                    del sys.modules[name]


def selected_pin(release, root: Path):
    """Distinguish unavailable history from an incompatible provider."""
    revision = release.load_lock().revision
    try:
        if not (root / ".git").exists():
            raise ValueError("No Git history")
        release.git(root, "cat-file", "-e", revision)
    except ValueError as error:
        raise RuntimeError(
            f"incomplete Perfeng replay: stage original provider commit {revision} "
            "in a full clone. See docs/development/provider-consumer-pin-qualification.md"
        ) from error
    return release.validate(infrastructure_root=root)


def snapshot(root: Path, repository: Path, origin: str) -> str:
    """Make a disposable Git commit of tracked worktree bytes, including staged additions."""
    git(root, "init", "--quiet", str(repository))
    git(repository, "remote", "add", "origin", origin)
    files = git(root, "ls-files", "--cached", "-z")
    git(
        root,
        f"--git-dir={repository}/.git",
        f"--work-tree={root}",
        "update-index",
        "--add",
        "--remove",
        "-z",
        "--stdin",
        data=files,
    )
    tree = git(repository, "write-tree").decode().strip()
    return (
        git(
            repository,
            "-c",
            "user.name=Replay",
            "-c",
            "user.email=replay@example.invalid",
            "commit-tree",
            tree,
            "-m",
            "Offline candidate",
        )
        .decode()
        .strip()
    )


def extract(runtime, repository: Path, revision: str, destination: Path) -> None:
    """Replay the same full tar archive consumed by the reviewed launcher."""
    content = runtime.git(repository, "archive", "--format=tar", revision)
    runtime.extract_archive(content, destination)


def preview(runtime, component: str, action: str, source: Path, cwd: Path, scratch: Path):
    """Run the actual isolated preview under recorded native-tool traps."""
    tools = scratch / "tools"
    tools.mkdir(exist_ok=True)
    for name in ("docker", "kind", "kubectl", "helm", "tofu", "terraform", "argocd"):
        trap = tools / name
        trap.write_text('#!/bin/sh\necho "$0" >> "$HOME/invoked"\nexit 97\n')
        trap.chmod(0o700)
    state = scratch / "state"
    state.mkdir(exist_ok=True)
    with patch.object(runtime, "ROOT", state):
        command = runtime.provider_command(source, component, action, execute=False)
    assert "--execute" not in command
    assert command[-2:] == ["--state-root", str(state)]
    result = run_tool(command, cwd, timeout=15, env={"HOME": str(scratch), "PATH": str(tools)})
    assert not (scratch / "invoked").exists(), "Preview invoked a native tool"
    assert state.is_dir() and not list(state.iterdir()), "Preview wrote state or receipts"
    assert not (source / ".local").exists() and not (cwd / ".local").exists()
    assert result.returncode == 0, (component, action, result.returncode)
    assert max(len(result.stdout), len(result.stderr)) <= DIAGNOSTIC_LIMIT
    return (
        result.returncode,
        result.stdout.replace(bytes(source), b"<archive>"),
        result.stderr.replace(bytes(source), b"<archive>"),
    )
