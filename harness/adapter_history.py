"""Compare complete definitions and active procedures without publishing their content."""

import ast
import hashlib
from collections import Counter, defaultdict
from pathlib import Path

from .check_docs import ShellFenceRole, runbook_fences
from .sprawl import _route_targets, _runnable_python, module_alias

type Units = dict[str, Counter[str]]


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _changes(before: Units, after: Units) -> dict[str, int]:
    """Cancel exact matches at the same path first, then pair moves one-to-one."""
    lost: Counter[str] = Counter()
    gained: Counter[str] = Counter()
    for name in before.keys() | after.keys():
        old, new = before.get(name, Counter()), after.get(name, Counter())
        lost.update(old - new)
        gained.update(new - old)
    moved = lost & gained
    return {
        "before": sum(group.total() for group in before.values()),
        "after": sum(group.total() for group in after.values()),
        "moved": moved.total(),
        "removed": (lost - moved).total(),
        "added": (gained - moved).total(),
    }


class Snapshot:
    def __init__(self):
        self.code: Units = defaultdict(Counter)
        self.procedures: Units = defaultdict(Counter)
        self.roles: dict[str, str] = {}
        self.aliases = set()

    def add(self, name: str, data: bytes) -> None:
        path = Path(name)
        if path.suffix == ".md":
            for fence in runbook_fences(name, data.decode()):
                if fence.role == ShellFenceRole.OPERATION:
                    self.procedures[name][_digest(fence.text)] += 1
        if path.suffix != ".py" or path.parts[0] not in {"scripts", "src"}:
            return
        tree = ast.parse(data, filename=name)
        if path.parent == Path("scripts") and path.name != "__init__.py":
            self._adapter(name, path, data, tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                self.code[name][_digest(ast.dump(node))] += 1

    def _adapter(self, name: str, path: Path, data: bytes, tree: ast.Module) -> None:
        if not _route_targets(tree):
            self.roles[name] = "implementation"
        else:
            self.roles[name] = "command" if _runnable_python(path, data, tree) else "import-only"
            if module_alias(tree):
                self.aliases.add(name)

    def summary(self):
        return {
            **dict.fromkeys(("command", "import-only", "implementation"), 0),
            **Counter(self.roles.values()),
            "import_only_aliases": sum(self.roles[n] == "import-only" for n in self.aliases),
        }

    def compare(self, current: "Snapshot"):
        return {
            "baseline": self.summary(),
            "current": current.summary(),
            "added_paths": sorted(current.roles.keys() - self.roles.keys()),
            "removed_paths": sorted(self.roles.keys() - current.roles.keys()),
            "reclassified": {
                name: [role, current.roles[name]]
                for name, role in self.roles.items()
                if name in current.roles and current.roles[name] != role
            },
            "python_functions": _changes(self.code, current.code),
            "active_procedures": _changes(self.procedures, current.procedures),
        }
