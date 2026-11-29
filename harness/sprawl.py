"""Find executable entry points that differ from the audited inventory."""

import ast
import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

_MAKE_RULE = re.compile(r"^ *([\w./%+-]+(?: +[\w./%+-]+)*) *&?:(?!=)", re.MULTILINE)
_JUST_RULE = re.compile(r"^(?:alias +([\w-]+) *:=|([\w-]+)(?: +[^:\n]*)? *:(?!=))", re.MULTILINE)


class InventoryUnavailable(Exception):
    """The checkout inventory could not be read."""


def _working_tree(root: Path) -> list[str]:
    if not (root / ".git").exists():
        raise InventoryUnavailable("the harness must run from a Git checkout")
    try:
        result = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError as error:
        raise InventoryUnavailable("Git is unavailable on PATH") from error
    except OSError as error:
        raise InventoryUnavailable(f"cannot run Git: {error}") from error
    if result.returncode:
        raise InventoryUnavailable(os.fsdecode(result.stderr).strip())
    return sorted(set(os.fsdecode(result.stdout).split("\0")) - {""})


def _runnable_python(path: Path) -> bool:
    if path.name == "__main__.py":
        return True
    source = path.read_bytes()
    first_line = source.split(b"\n", 1)[0]
    if first_line.startswith(b"#!") and b"python" in first_line:
        return True
    if b"__main__" not in source:
        return False
    for node in ast.walk(ast.parse(source, filename=str(path))):
        if not isinstance(node, ast.Compare) or not isinstance(node.ops[0], ast.Eq):
            continue
        left, right = node.left, node.comparators[0]
        for name, value in ((left, right), (right, left)):
            if (
                isinstance(name, ast.Name)
                and name.id == "__name__"
                and isinstance(value, ast.Constant)
                and value.value == "__main__"
            ):
                return True
    return False


def _workflow_steps(workflow: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    steps = []
    for job_id, job in workflow["jobs"].items():
        defaults = workflow.get("defaults", {}).get("run", {}) | job.get("defaults", {}).get(
            "run", {}
        )
        entries = job.get("steps", [])
        if "uses" in job:
            entries = [job]
        for index, step in enumerate(entries, 1):
            keys = set(step) & {"run", "uses"}
            if len(keys) != 1:
                raise ValueError(f"{job_id} / step {index}: expected one run or uses entry")
            kind = keys.pop()
            command = step[kind]
            if not isinstance(command, str) or not command.strip():
                raise ValueError(f"{job_id} / step {index}: expected a nonempty {kind} command")
            command_line = command.strip().splitlines()[0]
            fallback = command_line if kind == "run" else command.partition("@")[0]
            name = step.get("id") or step.get("name") or fallback
            identity = f"{job_id} / {name}"
            contract = {
                key: step[key]
                for key in (kind, "env", "with", "secrets", "shell", "working-directory")
                if key in step
            }
            if kind == "run":
                contract = defaults | contract
            data = json.dumps(contract, sort_keys=True, default=str).encode()
            steps.append((identity, kind, command_line, hashlib.sha256(data).hexdigest()))
    return steps


def _workflow_findings(path: Path, approved: dict[str, Any]) -> list[str]:
    try:
        from yaml import YAMLError, safe_load
    except ModuleNotFoundError as error:
        raise InventoryUnavailable(
            "PyYAML is unavailable in the active Python environment"
        ) from error

    try:
        steps = _workflow_steps(safe_load(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, AttributeError, KeyError, TypeError, YAMLError) as error:
        return [f"cannot inspect workflow steps: {error}"]

    findings = []
    seen = set()
    for name, kind, command, fingerprint in steps:
        if name in seen:
            findings.append(f"{name}: duplicate step identity. Give the step a unique id.")
        seen.add(name)
        entry = approved.get(name, {})
        declarative = entry.get("kind") == "declarative"
        if (
            declarative == (kind == "uses")
            and entry.get("command") == command
            and entry.get("sha256") == fingerprint
        ):
            continue
        if kind == "run":
            findings.append(
                f"{name}: unregistered or changed CI run command (inline shell). "
                "Use python -m harness for verification or review the operational obligation. "
                f"Current sha256 {fingerprint}"
            )
        else:
            findings.append(
                f"{name}: unregistered or changed Actions wiring. Current sha256 {fingerprint}"
            )
    return findings


def _task_findings(path: Path, name: str, inventory: dict[str, Any]) -> list[str]:
    kind = None
    if path.name.lower() in {"gnumakefile", "makefile"} or path.suffix == ".mk":
        kind = "Make"
    elif path.name.lower() == "justfile" or path.suffix == ".just":
        kind = "Just"
    if kind is None:
        return []

    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        return [f"cannot inspect {kind} targets: {error}"]
    if kind == "Make":
        targets = {target for rule in _MAKE_RULE.findall(source) for target in rule.split()}
        targets.discard(".PHONY")
    else:
        targets = {alias or recipe for alias, recipe in _JUST_RULE.findall(source)}
    approved = inventory.get(kind.lower(), {}).get(name, {})
    return [
        f"unregistered {kind} target {target!r}" for target in sorted(targets - approved.keys())
    ]


def inventory_findings(
    root: Path, inventory: dict[str, Any], compatibility: dict[str, Any]
) -> list[tuple[str, str]]:
    """Compare the manifest with the tracked and unignored working tree."""
    modules = set(inventory.get("python", {})) | set(compatibility)
    executables = set(inventory.get("executable", {}))
    findings = []
    for name in _working_tree(root):
        path = root / name
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue
        except OSError as error:
            findings.append((name, f"cannot inspect entry: {error}"))
            continue
        if not stat.S_ISREG(mode):
            continue
        if mode & 0o111 and name not in executables:
            findings.append((name, "unregistered executable file"))
        findings.extend((name, reason) for reason in _task_findings(path, name, inventory))
        if path.parent == root / ".github/workflows" and path.suffix in {".yaml", ".yml"}:
            approved = inventory.get("ci", {}).get(name, {})
            findings.extend((name, reason) for reason in _workflow_findings(path, approved))
        if path.suffix != ".py":
            continue
        try:
            runnable = _runnable_python(path)
        except (OSError, SyntaxError) as error:
            findings.append((name, f"cannot inspect Python entry point: {error}"))
            continue
        if runnable and name not in modules:
            findings.append((name, "unregistered runnable Python module"))
    return findings
