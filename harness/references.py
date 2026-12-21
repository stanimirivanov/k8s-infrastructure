"""Resolve documented test examples against the checkout and actual pytest collection."""

import os
import re
import shlex
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

from .native import run_tool

_LIFECYCLE = "docs/development/registered-kind-lifecycle.md"
_CASES = "tests/test_kind_just.py"
_FILE = re.compile(
    r"(?<![\w/])(?:\./)?((?:harness/)?tests/(?:[\w-]+/)*[\w*-]+\.py|test_[\w*]+\.py)"
    r"((?:::[\w-]+)*(?:\[[^\]\n]+\])?)"
)
_MODULE = re.compile(r"\b((?:harness\.)?tests\.test_\w+)((?:\.\w+)*)")
_METHOD = re.compile(r"(?<![\w.:/])\btest_\w+\b(?!\.py)")
_MAX_OUTPUT = 2**20


def _collect(root: Path, keyword: str | None = None, *, lifecycle_only: bool = False) -> set[str]:
    # Only a single literal keyword expression may enter this fixed command.
    # Never forward a path, plugin or option list from a guide.
    result = run_tool(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "--collect-only",
            *([f"-k={keyword}"] if keyword is not None else []),
            "--disable-socket",
            "--color=no",
            "-q",
            "-p",
            "no:cacheprovider",
            *([_CASES] if lifecycle_only else []),
        ],
        root,
        timeout=30,
        stdout_limit=_MAX_OUTPUT,
        env={
            **os.environ,
            "PYTEST_ADDOPTS": "",
            "PYTEST_PLUGINS": "",
            "KUBECONFIG": os.devnull,
            "DOCKER_HOST": "unix:///nonexistent",
        },
    )
    if result.returncode or len(result.stdout) > _MAX_OUTPUT:
        raise ValueError("pytest collection failed or exceeded its output bound")
    nodes = set()
    for line in result.stdout.decode().splitlines():
        if ".py::" in line:
            nodes.add(line)
            base = line.partition("[")[0]
            nodes.add(base)
            nodes.add(base.rpartition("::")[0])
    return nodes


def _files(root: Path, spelling: str) -> list[str]:
    if "/" in spelling:
        candidates = root.glob(spelling)
    else:
        candidates = (
            path for folder in ("tests", "harness/tests") for path in (root / folder).glob(spelling)
        )
    return [
        path.relative_to(root).as_posix()
        for path in candidates
        if path.is_file() and path.resolve().is_relative_to(root.resolve())
    ]


def check_references(root: Path, lines: Iterable[tuple[str, int, str]]) -> list[str]:
    """Resolve filenames, unittest targets, pytest node IDs and lifecycle methods."""
    errors = []
    selectors = []
    methods = []
    for name, line, text in lines:
        location = f"{name}:{line}"
        paths = []
        for file, suffix in _targets(text):
            files = _files(root, file)
            if not files:
                errors.append(f"{location}: missing test file {file}")
            elif suffix:
                selectors.extend((location, path + suffix) for path in files)
            paths.extend(files)
        if "pytest" in text and "-k" in text:
            errors.extend(_keywords(root, location, text, paths))
        if name == _LIFECYCLE:
            methods.extend((location, method) for method in _METHOD.findall(text))
    if selectors or methods:
        errors.extend(_resolve(root, selectors, methods))
    return errors


def _resolve(
    root: Path, selectors: list[tuple[str, str]], methods: list[tuple[str, str]]
) -> list[str]:
    try:
        nodes = _collect(root, lifecycle_only=not selectors)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        location = (selectors or methods)[0][0]
        return [f"{location}: cannot verify test references ({exc}). Run pytest --collect-only."]
    errors = [
        f"{location}: unknown test selector {node}"
        for location, node in selectors
        if node not in nodes
    ]
    known = {node.split("::")[-1] for node in nodes if node.startswith(_CASES + "::")}
    errors.extend(
        f"{location}: missing {method} in {_CASES}"
        for location, method in methods
        if method not in known
    )
    return errors


def _targets(text: str) -> Iterable[tuple[str, str]]:
    yield from _FILE.findall(text)
    for module, member in _MODULE.findall(text):
        yield module.replace(".", "/") + ".py", member.replace(".", "::")


def _keywords(root: Path, location: str, text: str, paths: list[str]) -> list[str]:
    try:
        args = shlex.split(text.partition("pytest")[2])
        if "-k" in args:
            expression = args[args.index("-k") + 1]
        else:
            expression = next((arg[3:] for arg in args if arg.startswith("-k=")), None)
            if expression is None:
                return []
        if not expression.strip():
            raise ValueError("empty keyword")
        nodes = _collect(root, expression)
    except (IndexError, ValueError, OSError, subprocess.TimeoutExpired):
        return [f"{location}: invalid or unmatched pytest -k selector"]
    if paths and not any(node.partition("::")[0] in paths for node in nodes):
        return [f"{location}: no matching tests for -k {expression!r} in the named files"]
    return []
