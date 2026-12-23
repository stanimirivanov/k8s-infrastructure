"""Find executable entry points missing from the audited inventory."""

import ast
import hashlib
import json
import os
import re
import stat
import subprocess
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

from .cluster_tree import cluster_violation
from .manifest import WATCHDOG_SECONDS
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


def _working_tree(root: Path) -> dict[str, str]:
    if not (root / ".git").exists():
        raise InventoryUnavailable("the harness must run from a Git checkout")
    files = dict.fromkeys(_git_paths(root, "--others", "--exclude-standard"), "")
    for entry in _git_paths(root, "--cached", "--stage"):
        metadata, separator, name = entry.partition("\t")
        if not separator:
            raise InventoryUnavailable("Git ls-files returned an invalid index entry")
        mode, _, stage = metadata.split()
        if stage != "0":
            raise InventoryUnavailable("resolve index conflicts before measuring the tree")
        files[name] = mode
    return files


def _body(source: bytes) -> list[ast.stmt]:
    """Ignore formatting, comments and only the module docstring."""
    tree = ast.parse(source)
    body = tree.body[1:] if ast.get_docstring(tree) is not None else tree.body
    # Grouping is immaterial for direct re-exports. Keep the module, level,
    # order and local binding of every imported object.
    normalized = []
    for node in body:
        if isinstance(node, ast.ImportFrom):
            normalized.extend(
                ast.ImportFrom(node.module, [item], node.level) for item in node.names
            )
        else:
            normalized.append(node)
    return normalized


def _extracted(before: list[ast.stmt], after: list[ast.stmt]) -> bool:
    """A complete extraction leaves only same-name public package imports."""
    definitions = {
        node.name
        for node in before
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    forwarded: set[str] = set()
    for node in after:
        if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
            return False
        parts = node.module.removeprefix("src.").split(".")
        if parts[0] not in {"k8s_infrastructure_provider", "k8s_infrastructure_qualification"}:
            return False
        if any(part.startswith("_") for part in parts):
            return False
        for item in node.names:
            if (
                item.name.startswith("_")
                or item.name not in definitions
                or item.name in forwarded
                or item.asname not in (None, item.name)
            ):
                return False
            forwarded.add(item.name)
    return bool(forwarded)


def _adapter_violation(name: str, before: bytes, after: bytes, role: str | None) -> str | None:
    # #466 permits only the reviewed parser extraction from this exact frozen source.
    if (
        name == "scripts/providers/local_kind/minimal_demo/delegation/cli.py"
        and role is None
        and hashlib.sha256(before).hexdigest()
        == "a718766cd782287a51145c969e31c3b191d963df3be841e641174c7f85a24020"
        and hashlib.sha256(after).hexdigest()
        == "1092bca74b421b81b94b1044fe53818ffd77d2c83f9f8ec696e1452e9af635dd"
    ):
        return None
    if after.startswith(b"#!") and before.splitlines()[:1] != after.splitlines()[:1]:
        return "frozen interpreter changed. Keep dispatch in the reviewed command"
    old, new = _body(before), _body(after)
    if list(map(ast.dump, old)) == list(map(ast.dump, new)):
        return None
    if role is None and _extracted(old, new):
        return None
    if role is None:
        implementation = any(
            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for n in old
        )
        role = "migration implementation" if implementation else "import-only adapter"
    return f"frozen {role} changed. Move policy to src/ and review caller and removal conditions"


def reviewed_changes(root: Path, *paths: str) -> tuple[str, dict[str, str]]:
    """Return the reviewed revision and base blobs for tracked and new paths."""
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
    previous = dict.fromkeys(_git_paths(root, "--others", "--exclude-standard", "--", *paths), "")
    for name, (before, _, _) in _diff_blobs(root, revision, *paths).items():
        previous[name] = before
    return revision, previous


def _diff_blobs(
    root: Path, revision: str, *paths: str, staged: bool = False
) -> dict[str, tuple[str, str, bytes]]:
    """Read both object IDs and the destination mode without consulting worktree content."""
    changes = _git_bytes(
        root,
        "diff",
        *(["--cached"] if staged else []),
        "--raw",
        "--no-ext-diff",
        "-z",
        "--no-abbrev",
        "--no-renames",
        "--diff-filter=AMT",
        revision,
        "--",
        *paths,
    ).split(b"\0")
    if changes.pop() or len(changes) % 2:
        raise InventoryUnavailable("Git diff returned an incomplete path record")
    result = {}
    for header, path in zip(changes[::2], changes[1::2], strict=True):
        _, mode, before, after, status = header.split()
        result[os.fsdecode(path)] = (
            "" if status == b"A" else before.decode(),
            after.decode(),
            mode,
        )
    return result


def base_source(root: Path, blob: str) -> bytes:
    """New paths have no reviewed source."""
    return _git_bytes(root, "cat-file", "blob", blob) if blob else b""


def _changed_sources(root: Path) -> tuple[str, dict[str, str]]:
    revision, previous = reviewed_changes(root, "scripts", "clusters")
    # A staged edit to a frozen route can be masked by restoring only the
    # working copy. Include those paths even when the worktree matches base.
    staged = _git_bytes(
        root,
        "diff",
        "--cached",
        "--no-ext-diff",
        "--no-renames",
        "--name-only",
        "-z",
        revision,
        "--",
        "clusters",
    )
    for name in os.fsdecode(staged).split("\0")[:-1]:
        previous.setdefault(name, "")
    # #325 only. Retire the qualification bridge and its hashes with #326.
    for name, mode, before, after in (
        (
            "run.sh",
            b"100755",
            "4261aef419eb7d653d08afc5c4001216ddb9408e",
            "b0dce560d5d7fd259d8a824152152c3cd12ff139",
        ),
        (
            "lib/registration.sh",
            b"100644",
            "55fb1c8ba0a0fd09efd6a3e0365b0283f9fb57a7",
            "3c4540c05aeb78ff8fa25e3bf252fe8a46aaa38f",
        ),
    ):
        launcher = f"clusters/local-kind/registered-kind/{name}"
        path = root / launcher
        if previous.get(launcher) != before or path.is_symlink() or not path.is_file():
            continue
        index = _git_bytes(root, "ls-files", "--stage", "--", launcher).split()
        if (
            index[:2] in ([mode, before.encode()], [mode, after.encode()])
            and bool(path.stat().st_mode & 0o111) == (mode == b"100755")
            and _git_bytes(root, "hash-object", "--no-filters", launcher).decode().strip() == after
        ):
            del previous[launcher]
    return revision, previous


def _staged_findings(root: Path, revision: str, roles: dict[str, str]) -> list[tuple[str, str]]:
    findings = []
    for name, (before, after, mode) in _diff_blobs(root, revision, "scripts", staged=True).items():
        if not name.endswith(".py"):
            continue
        if not before:
            reason = "new legacy Python module. Move implementation to src/"
        elif mode != b"100644":
            reason = "expected a regular non-executable adapter"
        else:
            reason = _adapter_violation(
                name, base_source(root, before), base_source(root, after), roles.get(name)
            )
        if reason:
            findings.append((name, f"staged {reason}"))
    return findings


def _migration_findings(
    root: Path, revision: str, changes: dict[str, str]
) -> list[tuple[str, str]]:
    """Freeze the reviewed roles even when the candidate also edits the inventory."""
    manifest = tomllib.loads(_git_bytes(root, "show", f"{revision}:harness/manifest.toml").decode())
    try:
        commands = manifest["compatibility"]
        modules = manifest["inventory"]["python"]
    except (KeyError, TypeError) as error:
        raise InventoryUnavailable("missing reviewed adapter roles") from error
    if not isinstance(commands, dict) or not isinstance(modules, dict):
        raise InventoryUnavailable("invalid reviewed adapter roles")
    roles = dict.fromkeys(commands, "compatibility command") | modules
    findings = _staged_findings(root, revision, roles)
    for name, blob in changes.items():
        path = root / name
        if path.suffix != ".py":
            continue
        if path.is_symlink():
            findings.append((name, "cannot verify a Python symlink against its reviewed source"))
        elif not blob:
            findings.append((name, "new legacy Python module. Move implementation to src/"))
        elif path.is_file():
            reason = _adapter_violation(
                name, base_source(root, blob), path.read_bytes(), roles.get(name)
            )
            if reason:
                findings.append((name, reason))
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


def _runnable_python(path: Path, source: bytes, tree: ast.Module) -> bool:
    if path.name == "__main__.py":
        return True
    first_line = source.split(b"\n", 1)[0]
    if first_line.startswith(b"#!") and b"python" in first_line:
        return True
    for node in tree.body:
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


# Production-optional runner overhead outside the bounded setup steps.
_RUNNER_SECONDS = 60
_CANCEL_SECONDS = 60
_DIAGNOSTIC_SECONDS = 60
_HOSTED_CHECKS = {
    "kind-plan.yml": {"offline-plan": "kind-plan"},
    "validate.yml": {"supply-chain": "supply-chain", "workflows-asset": "workflows-asset"},
}


def _budget_findings(workflow: str, jobs: dict[str, Any]) -> list[str]:
    findings = []
    for name, check in _HOSTED_CHECKS.get(workflow, {}).items():
        job = jobs.get(name, {})
        steps = job.get("steps", [])
        if not steps or steps[-1].get("run") not in (
            f"exec python -m harness check {check}",
            f"exec python3 -m harness check {check}",
        ):
            findings.append(f"{name}: end the job with exec python -m harness check {check}")
            continue
        limits = [step.get("timeout-minutes") for step in steps[:-1]]
        if any(type(limit) is not int or limit <= 0 for limit in limits):
            findings.append(f"{name}: give each staging step a positive integer timeout-minutes")
            continue
        child = WATCHDOG_SECONDS[check] + _CANCEL_SECONDS + _DIAGNOSTIC_SECONDS
        required = sum(limits) * 60 + _RUNNER_SECONDS + child
        for scope, minutes, seconds in (
            ("job", job.get("timeout-minutes"), required),
            ("check step", steps[-1].get("timeout-minutes", job.get("timeout-minutes")), child),
        ):
            if type(minutes) is not int or minutes * 60 < seconds:
                findings.append(
                    f"{name}: timeout-minutes for {scope} must allow at least {seconds}s "
                    "for its watchdog, cancellation and diagnostics including applicable setup"
                )
    return findings


def _actions_findings(path: Path, approved: dict[str, Any], *, composite: bool) -> list[str]:
    try:
        from yaml import YAMLError

        from .action_pins import load_actions
    except ModuleNotFoundError as error:
        raise InventoryUnavailable(
            "PyYAML is unavailable in the active Python environment"
        ) from error

    try:
        document, findings = load_actions(path.read_text(encoding="utf-8"))
        if composite:
            action = document["runs"]
            if action["using"] != "composite":
                if approved:
                    raise ValueError("expected a composite action for the registered steps")
                return findings
            document = {"jobs": {"composite": {"steps": action["steps"]}}}
        steps = _workflow_steps(document, composite=composite)
    except (OSError, ValueError, AttributeError, KeyError, TypeError, YAMLError) as error:
        return [f"cannot inspect workflow steps: {error}"]

    findings.extend(_budget_findings(path.name, document["jobs"]))
    findings.extend(_wiring_findings(path, approved, steps, composite=composite))
    return findings


def _wiring_findings(
    path: Path,
    approved: dict[str, Any],
    steps: list[tuple[str, str, str, str]],
    *,
    composite: bool,
) -> list[str]:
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


def _task_findings(
    path: Path, name: str, inventory: dict[str, Any], counts: Counter[str]
) -> list[str]:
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
    approved = inventory[kind.lower()].get(name, {})
    findings = []
    if kind == "Make":
        rules = list(_MAKE_RULE.finditer(source))
        targets = {target for rule in rules for target in rule[1].split()}
        targets.discard(".PHONY")
        counts["make_targets"] += len(targets)
        for target in sorted(targets):
            role = approved.get(target, "")
            if role == "compatibility" or role.startswith("alias "):
                counts["make_aliases"] += 1
            if role.startswith("alias "):
                # Require the reviewed dependency-only rule up to the next target.
                bodies = [
                    source[
                        rule.end() : rules[i + 1].start() if i + 1 < len(rules) else None
                    ].strip()
                    for i, rule in enumerate(rules)
                    if target in rule[1].split()
                ]
                if bodies != [role.removeprefix("alias ")]:
                    findings.append(f"unregistered or changed Make alias {target!r}")
    else:
        targets = {alias or recipe for alias, recipe in _JUST_RULE.findall(source)}
        aliases = dict(re.findall(r"^alias\s+([\w-]+)\s*:=\s*([^\s#]+)", source, re.MULTILINE))
        counts["just_aliases"] += len(aliases)
        counts["just_recipes"] += len(targets - aliases.keys())
        for target in sorted(targets):
            expected = approved.get(target, "")
            if target in aliases or expected.startswith("alias "):
                if target not in aliases or expected != f"alias {aliases[target]}":
                    findings.append(f"unregistered or changed Just alias {target!r}")
    return findings + [
        f"unregistered {kind} target {target!r}" for target in sorted(targets - approved.keys())
    ]


def archive_summary(root: Path) -> str:
    """Measure an extracted Git archive with its own registry and the current scanner."""
    manifest = tomllib.loads((root / "harness/manifest.toml").read_text(encoding="utf-8"))
    surface = Surface(manifest["inventory"], manifest["compatibility"])
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if relative.parts[0] != ".git" and not path.is_symlink() and path.is_file():
            surface.inspect(path, relative.as_posix())
    return surface.summary()


class Surface:
    """Count operator routes without importing or executing scanned files."""

    def __init__(self, inventory: dict[str, Any], compatibility: dict[str, Any]) -> None:
        self.entries = set(compatibility).union(
            *(inventory[k] for k in ("python", "executable", "make", "just"))
        )
        self.fixtures = {
            path for path in inventory["python"] if path.startswith("harness/tests/fixtures/")
        }
        self.entries -= self.fixtures
        self.aliases: set[str] = set()
        self.ambiguous: set[str] = set()
        self.routes: dict[str, str] = {}
        self.inventory = inventory
        self.findings: list[tuple[str, str]] = []
        self.counts: Counter[str] = Counter()
        self.fingerprints: dict[str, str] = {}
        self.generated: dict[str, str] = {}
        self.shell: set[str] = set()
        self.runnable: set[str] = set()

    def inspect(self, path: Path, name: str) -> None:
        """Record one regular checkout or archived file."""
        if name in self.entries:
            self.counts["entries"] += 1
        if name in self.fixtures:
            self.counts["test_fixtures"] += 1
        self.findings.extend(
            (name, reason) for reason in _task_findings(path, name, self.inventory, self.counts)
        )
        if path.suffix.lower() == ".md":
            try:
                from .check_docs import ShellFenceRole, runbook_fences
            except ModuleNotFoundError as error:
                raise InventoryUnavailable("markdown-it-py is unavailable") from error
            fences = runbook_fences(name, path.read_text(encoding="utf-8"))
            self.counts.update(fence.role.value for fence in fences)
            self.counts["operation_lines"] += sum(
                len(f.text.splitlines()) for f in fences if f.role == ShellFenceRole.OPERATION
            )
            reviewed = [
                (f.role, f.language, f.text) for f in fences if f.role != ShellFenceRole.EXAMPLE
            ]
            if reviewed or (fences and name in self.inventory.get("runbook", {})):
                self.fingerprints[name] = hashlib.sha256(json.dumps(reviewed).encode()).hexdigest()

        elif path.suffix == ".py":
            source = path.read_bytes()
            tree = ast.parse(source, filename=name)
            if _runnable_python(path, source, tree):
                self.runnable.add(name)
            if not name.startswith(("tests/", "harness/tests/")):
                self._workers(tree, name, source)
            if Path(name).parent == Path("scripts") and path.name != "__init__.py":
                self._adapter(name, tree)
        elif path.suffix in {".sh", ".bash", ".zsh"}:
            self.shell.add(name)
        elif not path.suffix:
            with path.open("rb") as stream:
                if stream.read(2) == b"#!":
                    self.shell.add(name)

    def _adapter(self, name: str, tree: ast.Module) -> None:
        targets = _route_targets(tree)
        if module_alias(tree):
            self.aliases.add(name)
            if len(targets.split()) != 1:
                self.ambiguous.add(name)
        if targets or name in self.inventory.get("routes", {}):
            self.routes[name] = targets

    def _workers(self, tree: ast.Module, name: str, source: bytes) -> None:
        """Fingerprint generated scripts without evaluating their expressions."""
        for node in ast.walk(tree):
            match node:
                case ast.Constant(value=str() | bytes() as value):
                    if len(value) > 2 and value[:2] in ("#!", b"#!"):
                        break
                case ast.JoinedStr(values=[ast.Constant(value="#!"), *_]):
                    break
                case ast.Call(
                    func=ast.Attribute(attr="chmod"), args=[*_, ast.Constant(value=int() as mode)]
                ) if mode & 0o111:
                    break
        else:
            return
        self.generated[name] = hashlib.sha256(source).hexdigest()

    def metrics(self) -> dict[str, int]:
        """Return counts only, without host paths or command text."""
        imports = self.routes.keys() - self.runnable
        counts = {
            key: self.counts[key]
            for key in (
                "entries",
                "test_fixtures",
                "make_targets",
                "make_aliases",
                "just_recipes",
                "just_aliases",
                "operation",
                "operation_lines",
                "example",
                "archived",
            )
        }
        counts.update(
            module_aliases=len(self.aliases),
            import_only_aliases=len(self.aliases & imports),
            shell_libraries=len(self.shell - self.inventory["executable"].keys()),
            generated=len(self.generated),
            imports=len(imports),
            import_targets=len({t for n in imports for t in self.routes[n].split()}),
            commands=len(self.routes) - len(imports),
            implementations=len({t for targets in self.routes.values() for t in targets.split()}),
        )
        return counts

    def summary(self) -> str:
        return " ".join(f"{key}={value}" for key, value in self.metrics().items())


def module_alias(tree: ast.Module) -> bool:
    """Distinguish module identity from re-exporting individual objects."""
    return any(
        isinstance(node, ast.Assign)
        and ast.unparse(node.value) == "_implementation"
        and any(ast.unparse(target) == "sys.modules[__name__]" for target in node.targets)
        for node in ast.walk(tree)
    )


def _route_targets(tree: ast.Module) -> str:
    """Resolve the checkout adapters' explicit module aliases and re-exports."""
    aliases = set()
    exports = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        module = ("scripts." if node.level else "") + node.module
        for item in node.names:
            if item.asname == "_implementation":
                aliases.add(f"{module}.{item.name}")
            elif item.name == "main" or item.name == item.asname:
                exports.add(module)
    return " ".join(sorted(aliases or exports))


def inventory_findings(
    root: Path, inventory: dict[str, Any], compatibility: dict[str, Any]
) -> tuple[list[tuple[str, str]], str]:
    """Compare the manifest with the tracked and unignored work tree.

    Return path/reason diagnostics and a path-free inventory summary.

    Raises:
        InventoryUnavailable: Git failed or a parser was unavailable.
            Treat this outcome as incomplete evidence.
    """
    modules = set(inventory.get("python", {})) | set(compatibility)
    executables = set(inventory.get("executable", {}))
    surface = Surface(inventory, compatibility)
    findings = surface.findings
    files = _working_tree(root)
    revision, changes = _changed_sources(root)
    for name, index_mode in sorted(files.items()):
        path = root / name
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue
        except OSError as error:
            findings.append((name, f"cannot inspect entry: {error}"))
            continue
        try:
            if name.startswith("clusters/"):
                reason = cluster_violation(root, name, mode, index_mode, changed=name in changes)
                if reason:
                    findings.append((name, f"clusters/ is declarative. {reason}"))
                    changes.pop(name, None)  # Never parse a rejected or redirected Python file.
                    continue
            if not stat.S_ISREG(mode):
                continue
            surface.inspect(path, name)
        except (OSError, ValueError, SyntaxError) as error:
            findings.append((name, f"cannot measure operator surface: {error}"))
            continue
        if (index_mode == "100755" or mode & 0o111) and name not in executables:
            findings.append((name, "unregistered executable file"))
        workflow = path.parent == root / ".github/workflows" and path.suffix in {".yaml", ".yml"}
        action = path.name in {"action.yaml", "action.yml"}
        if workflow or action:
            approved = inventory.get("ci", {}).get(name, {})
            findings.extend(
                (name, reason) for reason in _actions_findings(path, approved, composite=action)
            )
        if name in surface.runnable and name not in modules:
            findings.append((name, "unregistered runnable Python module"))
    for name, targets in surface.routes.items():
        if not targets or inventory["routes"].get(name) != targets:
            findings.append((name, "unregistered or changed import route"))
    for name in sorted(surface.shell - executables - inventory["shell"].keys()):
        findings.append((name, "unregistered shell wrapper or library"))
    for section, label, observed in (
        ("generated", "generated launcher", surface.generated),
        ("runbook", "shell procedure", surface.fingerprints),
    ):
        for name, digest in observed.items():
            if inventory[section].get(name) != digest:
                findings.append((name, f"unregistered or changed {label}. Current sha256 {digest}"))
    try:
        findings.extend(_migration_findings(root, revision, changes))
    except (OSError, SyntaxError, ValueError) as error:
        raise InventoryUnavailable(f"cannot compare legacy Python: {error}") from error
    return findings, surface.summary()
