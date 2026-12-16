"""Find executable entry points missing from the audited inventory."""

import ast
import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

from .native import DIAGNOSTIC_LIMIT, run_tool

_MAKE_RULE = re.compile(r"^ *([\w./%+-]+(?:[ \t]+[\w./%+-]+)*)[ \t]*&?:(?!=)", re.MULTILINE)
_JUST_RULE = re.compile(r"^(?:alias +([\w-]+) *:=|([\w-]+)(?: +[^:\n]*)? *:(?!=))", re.MULTILINE)
_GIT_TIMEOUT = 10
_GIT_INVENTORY_LIMIT = 4 * 1024 * 1024
_SHARED_HARNESS_COMMAND = re.compile(
    r"(?:(?:exec )?python3?|uv run --locked(?: --offline)? python) -m harness "
    r"(?:lint|stage (?:edit|commit|drift)|check [\w-]+(?: --pr-event)?|"
    r'hosted-check (?:kind-tofu|baseline-argocd) "\$RUNNER_TEMP")',
    re.ASCII,
)

# Preserve exact fingerprints for staged checks and documented rollback.
# A new manifest fingerprint cannot approve more legacy inline shell.
_LEGACY_HARNESS_STEPS = {
    "kind-plan.yml": {
        "offline-plan / Exercise registered lifecycle and reviewed legacy fixtures without cluster access": (
            "b1956bbc429ddcf371c76fa709d7b3b734b1349d357ffd9c5ff7750de6e27911"
        ),
    },
    "pr-metadata.yml": {
        "issue-linked-pr-metadata / Validate pull request event": (
            "53ca35903ca04e8ace236a2419435961a61f70b9d3dc97f98fe550b4e14a1223"
        ),
    },
    "validate.yml": {
        "validate / make doctor": "a2a553decc1a38d8a06103166c5a81b7f8a4eac57155b3f981573962a87ea06c",
        "validate / make verify": "2a7130c7dd7ad99e597cf03f636a2d24fcd13e0dc740136cb8699e4530c49b95",
        "validate / Validate kind substrate offline": (
            "906bddd0874e8a19d897176b9d87e1e53162f8c2d856495bae440bb4a09f21f0"
        ),
        "validate / Verify the baseline Argo CD overlay from pinned inputs": (
            "0d5c190eb414860fe4f4e1d9f3dbabb6d5dfe4418baf0bd95a41ad6d91060686"
        ),
        "supply-chain / make supply-chain": (
            "643dba5c31712f1ce4a70fa1a1785625420f9989b8cc963d0c39b6ffc65051f6"
        ),
        "workflows-asset / make workflows-asset-check": (
            "7934d6221d0925f0868942c1a8a0d685c59c3cfb05e8162499c6d4f4b1ea0d82"
        ),
    },
}


class InventoryUnavailable(Exception):
    """Signal incomplete inventory when a prerequisite fails."""


def _git_bytes(root: Path, command: str, *args: str) -> bytes:
    try:
        result = run_tool(
            ["git", command, *args],
            root,
            timeout=_GIT_TIMEOUT,
            stdout_limit=_GIT_INVENTORY_LIMIT,
        )
    except FileNotFoundError as error:
        raise InventoryUnavailable("Git is unavailable on PATH") from error
    except subprocess.TimeoutExpired as error:
        raise InventoryUnavailable(f"Git {command} timed out after {_GIT_TIMEOUT}s") from error
    except OSError as error:
        raise InventoryUnavailable(f"cannot run Git: {error}") from error
    if result.returncode:
        detail = result.stderr[:DIAGNOSTIC_LIMIT].decode("utf-8", errors="replace").strip()
        if len(result.stderr) > DIAGNOSTIC_LIMIT:
            detail += " [Native diagnostic output truncated.]"
        message = f"Git {command} exited with status {result.returncode}"
        raise InventoryUnavailable(f"{message}: {detail}" if detail else message)
    if len(result.stdout) > _GIT_INVENTORY_LIMIT:
        raise InventoryUnavailable(f"Git {command} inventory exceeded its output limit")
    return result.stdout


def _git_paths(root: Path, *flags: str) -> list[str]:
    data = _git_bytes(root, "ls-files", "-z", *flags)
    if data and not data.endswith(b"\0"):
        raise InventoryUnavailable("Git ls-files returned an incomplete path record")
    return os.fsdecode(data).split("\0")[:-1]


def _working_tree(root: Path) -> dict[str, bool]:
    if not (root / ".git").exists():
        raise InventoryUnavailable("the harness must run from a Git checkout")
    files = dict.fromkeys(_git_paths(root, "--others", "--exclude-standard"), False)
    for entry in _git_paths(root, "--cached", "--stage"):
        metadata, separator, name = entry.partition("\t")
        if not separator:
            raise InventoryUnavailable("Git ls-files returned an invalid index entry")
        files[name] = files.get(name, False) or metadata.startswith("100755 ")
    return files


def _implementation(source: bytes) -> tuple[set[str], int]:
    """Measure definitions and executable statements, excluding imports and docstrings."""
    names: set[str] = set()
    count = 0

    def visit(node: ast.AST, scope: str) -> None:
        nonlocal count
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(scope + node.name)
            scope += node.name + "."
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            return
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            return
        count += isinstance(node, ast.stmt)
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(ast.parse(source), "")
    return names, count


def _changed_sources(root: Path) -> dict[str, str]:
    """Map changed paths to their base blob IDs, leaving new files empty."""
    base = os.environ.get("REFACTOR_BASE")
    if base is None:
        base = "refs/remotes/origin/main"
        if not _git_bytes(root, "for-each-ref", "--format=%(refname)", base):
            raise InventoryUnavailable(
                "No origin/main. Set REFACTOR_BASE to a reviewed local commit."
            )
    if not base or base.startswith("-"):
        raise InventoryUnavailable("invalid REFACTOR_BASE")
    revision = _git_bytes(root, "rev-parse", "--verify", f"{base}^{{commit}}").decode().strip()
    changes = _git_bytes(
        root,
        "diff",
        "--raw",
        "--no-ext-diff",
        "-z",
        "--no-abbrev",
        "--no-renames",
        "--diff-filter=AMT",
        revision,
        "--",
        "scripts",
        "clusters",
        "tests",
    ).split(b"\0")
    previous = dict.fromkeys(
        _git_paths(root, "--others", "--exclude-standard", "--", "scripts", "clusters", "tests"), ""
    )
    if changes.pop() or len(changes) % 2:
        raise InventoryUnavailable("Git diff returned an incomplete path record")
    for header, path in zip(changes[::2], changes[1::2], strict=True):
        previous[os.fsdecode(path)] = "" if header.endswith(b"A") else header.split()[2].decode()
    return previous


def _migration_findings(root: Path) -> list[tuple[str, str]]:
    """Compare legacy implementation with the local or supplied PR base."""
    findings = []
    for name, blob in _changed_sources(root).items():
        path = root / name
        if path.suffix != ".py":
            continue
        if path.is_symlink():
            findings.append((name, "cannot verify a Python symlink against its reviewed source"))
            continue
        if not path.is_file():
            continue
        before = _git_bytes(root, "cat-file", "blob", blob) if blob else b""
        if name.startswith("tests/"):
            if len(before.splitlines()) < 1000:
                continue
            added = _implementation(path.read_bytes())[0] - _implementation(before)[0]
            if any(item.rsplit(".", 1)[-1].startswith("test_") for item in added):
                findings.append((name, "put new tests in a focused sibling module"))
            continue
        old, size = _implementation(before)
        new, current = _implementation(path.read_bytes())
        if not blob or new - old or current > size:
            detail = ", ".join(sorted(new - old)) or f"{size} to {current} statements"
            findings.append(
                (
                    name,
                    f"legacy Python growth ({detail}). Move implementation to src/ "
                    "and retain only existing compatibility routes",
                )
            )
    return findings


def _main_guard(test: ast.AST) -> bool:
    for node in ast.walk(test):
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


def _runnable_python(path: Path) -> bool:
    if path.name == "__main__.py":
        return True
    source = path.read_bytes()
    first_line = source.split(b"\n", 1)[0]
    if first_line.startswith(b"#!") and b"python" in first_line:
        return True
    for node in ast.parse(source, filename=str(path)).body:
        if isinstance(node, ast.If) and _main_guard(node.test):
            return True
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            if isinstance(node.exc.func, ast.Name) and node.exc.func.id == "SystemExit":
                return True
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            function = node.value.func
            if isinstance(function, ast.Name) and function.id == "main":
                return True
            if (
                isinstance(function, ast.Attribute)
                and function.attr == "exit"
                and isinstance(function.value, ast.Name)
                and function.value.id == "sys"
            ):
                return True
    return False


def _workflow_steps(
    workflow: dict[str, Any], *, composite: bool = False
) -> list[tuple[str, str, str, str]]:
    fields = ("env", "with", "secrets", "shell", "working-directory")
    if composite:
        fields += ("if", "continue-on-error")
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
            contract = {key: step[key] for key in (kind, *fields) if key in step}
            if kind == "run":
                contract = defaults | contract
            data = json.dumps(contract, sort_keys=True, default=str).encode()
            steps.append((identity, kind, command.strip(), hashlib.sha256(data).hexdigest()))
    return steps


def _actions_findings(path: Path, approved: dict[str, Any], *, composite: bool) -> list[str]:
    try:
        from yaml import YAMLError, safe_load
    except ModuleNotFoundError as error:
        raise InventoryUnavailable(
            "PyYAML is unavailable in the active Python environment"
        ) from error

    try:
        document = safe_load(path.read_text(encoding="utf-8"))
        if composite:
            action = document["runs"]
            if action["using"] != "composite":
                if approved:
                    raise ValueError("expected a composite action for the registered steps")
                return []
            document = {"jobs": {"composite": {"steps": action["steps"]}}}
        steps = _workflow_steps(document, composite=composite)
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
        legacy = _LEGACY_HARNESS_STEPS.get(path.name, {}).get(name)
        if (
            kind == "run"
            and (entry.get("kind") == "harness" or legacy is not None)
            and legacy != fingerprint
            and not _SHARED_HARNESS_COMMAND.fullmatch(command)
        ):
            findings.append(
                f"{name}: inline shell in a verification step. "
                "Use a single python -m harness command. "
                f"Current sha256 {fingerprint}"
            )
            continue
        if (
            declarative == (kind == "uses")
            and entry.get("command") == command.splitlines()[0]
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
    if composite:
        findings.extend(
            f"{name}: missing registered action step" for name in sorted(approved.keys() - seen)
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
    """Compare the manifest with the tracked and unignored work tree.

    Return (path, reason) diagnostics for policy violations. An empty
    list means scanning completed and found no violations.

    Raises:
        InventoryUnavailable: Git or PyYAML failed or was unavailable.
            Treat this outcome as incomplete evidence.
    """
    modules = set(inventory.get("python", {})) | set(compatibility)
    executables = set(inventory.get("executable", {}))
    findings = []
    for name, indexed_executable in sorted(_working_tree(root).items()):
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
        if (indexed_executable or mode & 0o111) and name not in executables:
            findings.append((name, "unregistered executable file"))
        findings.extend((name, reason) for reason in _task_findings(path, name, inventory))
        workflow = path.parent == root / ".github/workflows" and path.suffix in {".yaml", ".yml"}
        action = path.is_relative_to(root / ".github/actions") and path.name in {
            "action.yaml",
            "action.yml",
        }
        if workflow or action:
            approved = inventory.get("ci", {}).get(name, {})
            findings.extend(
                (name, reason) for reason in _actions_findings(path, approved, composite=action)
            )
        if path.suffix != ".py":
            continue
        try:
            runnable = _runnable_python(path)
        except (OSError, SyntaxError) as error:
            findings.append((name, f"cannot inspect Python entry point: {error}"))
            continue
        if runnable and name not in modules:
            findings.append((name, "unregistered runnable Python module"))
    try:
        findings.extend(_migration_findings(root))
    except (OSError, SyntaxError, ValueError) as error:
        raise InventoryUnavailable(f"cannot compare legacy Python: {error}") from error
    return findings
