"""Measure only disposable fixtures. Never relay child output to the operator."""

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from harness.native import DIAGNOSTIC_LIMIT, run_tool

ENV = {
    "PATH": "/usr/bin:/bin",
    "LC_ALL": "C",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
}


@dataclass(frozen=True)
class Observation:
    status: str
    locations: tuple[tuple[str, int, str], ...] = ()


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError
    return record


def _locations(candidate: str, data: object) -> list[tuple[str, int, str]]:
    if candidate == "gitleaks" and isinstance(data, list):
        if any(not isinstance(row, dict) or row.get("Secret") != "REDACTED" for row in data):
            raise ValueError
        return [(row["File"], row["StartLine"], row["RuleID"]) for row in data]
    if candidate != "detect-secrets" or not isinstance(data, dict):
        raise ValueError
    return _baseline(data)


def _baseline(data: dict) -> list[tuple[str, int, str]]:
    plugins = data["plugins_used"]
    if not isinstance(plugins, list) or not plugins:
        raise ValueError
    if any(not isinstance(plugin, dict) or not plugin.get("name") for plugin in plugins):
        raise ValueError
    if data["version"] != "1.5.0" or not isinstance(data["results"], dict):
        raise ValueError
    return _hits(data["results"])


def _hits(results: dict) -> list[tuple[str, int, str]]:
    rows = []
    for path, hits in results.items():
        if not isinstance(hits, list) or not hits:
            raise ValueError
        for hit in hits:
            if hit["filename"] != path or "hashed_secret" not in hit:
                raise ValueError
            rows.append((path, hit["line_number"], hit["type"]))
    return rows


def _validate(root: Path, candidate: str, child: subprocess.CompletedProcess[bytes]) -> Observation:
    if child.stderr or len(child.stdout) > DIAGNOSTIC_LIMIT:
        raise ValueError
    rows = _locations(candidate, json.loads(child.stdout, object_pairs_hook=_unique))
    if child.returncode != (3 if candidate == "gitleaks" and rows else 0):
        raise ValueError
    for name, line, rule in rows:
        if not isinstance(name, str) or Path(name).name != name or not (root / name).is_file():
            raise ValueError
        if type(line) is not int or line < 1 or not isinstance(rule, str) or not rule:
            raise ValueError
    return Observation("detected" if rows else "clean", tuple(sorted(rows)))


def observe(
    root: Path, command: list[str], candidate: str, sentinels: set[str], timeout: int = 10
) -> Observation:
    """Reject missing tools, timeouts and untrusted reports without forwarding diagnostics."""
    try:
        child = run_tool(command, root, env=ENV, timeout=timeout)
        if any(value.encode() in child.stdout + child.stderr for value in sentinels):
            return Observation("incomplete-disclosure")
        return _validate(root, candidate, child)
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError, RecursionError):
        return Observation("incomplete")


def git(repo: Path, *args: str) -> bytes:
    """Run Git with no inherited configuration in a generated repository."""
    result = run_tool(["git", *args], repo, env=ENV, timeout=5)
    if result.returncode or result.stderr or len(result.stdout) > DIAGNOSTIC_LIMIT:
        raise ValueError("fixture Git operation failed")
    return result.stdout


def snapshot(repo: Path, target: Path, expected: dict[str, str]) -> str:
    """Copy only known synthetic index blobs into a fresh private directory."""
    try:
        if not (repo / ".git").is_dir() or git(
            repo, "rev-parse", "--show-toplevel"
        ).strip() != bytes(repo):
            return "incomplete"
        paths = git(repo, "diff", "--cached", "--no-textconv", "--no-ext-diff", "--name-only", "-z")
        if paths != b"".join(name.encode() + b"\0" for name in sorted(expected)):
            return "incomplete"
        target.mkdir(mode=0o700)
        for name, value in expected.items():
            content = git(repo, "cat-file", "blob", ":" + name)
            if Path(name).name != name or content != value.encode():
                return "incomplete"
            (target / name).write_bytes(content)
        return "ready"
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return "incomplete"
