"""Find compatibility references as data, without importing the measured checkout."""

import ast
import re
from collections import defaultdict, deque
from collections.abc import Iterator
from dataclasses import dataclass
from importlib.util import resolve_name

from .check_docs import _instruction_lines

_REFERENCE = re.compile(r"(?<![\w./])scripts(?:\.(\w+)|/(\w+)\.py\b)")
_FROM = re.compile(r"\bfrom\s+scripts\s+import\s+(\w+)")
_DYNAMIC = {"import_module", "__import__", "run_module", "run_path", "patch"}


@dataclass(frozen=True, order=True)
class Reference:
    module: str
    kind: str
    location: str


def module_name(path: str) -> str:
    return path.removesuffix(".py").replace("/", ".").removesuffix(".__init__")


def _imports(path: str, node: ast.ImportFrom) -> Iterator[str]:
    module = node.module or ""
    if node.level:
        package = (
            module_name(path)
            if path.endswith("/__init__.py")
            else module_name(path).rpartition(".")[0]
        )
        try:
            module = resolve_name("." * node.level + module, package)
        except ImportError:
            return
    yield module
    for alias in node.names:
        yield f"{module}.{alias.name}"


def _names(value: str) -> Iterator[str]:
    for dotted, file in _REFERENCE.findall(value):
        yield "scripts." + (dotted or file)
    for name in _FROM.findall(value):
        yield "scripts." + name


def _relative(value: str, package: ast.expr, path: str) -> str | None:
    if isinstance(package, ast.Constant) and isinstance(package.value, str):
        parent = package.value
    elif isinstance(package, ast.Name) and package.id == "__package__":
        parent = module_name(path.rsplit("/", 1)[0]) if "/" in path else ""
    else:
        return None
    try:
        return resolve_name(value, parent)
    except ImportError:
        return None


def _dynamic(node: ast.Call, name: str, path: str, seen: set[ast.Constant]) -> Iterator[Reference]:
    arg = node.args[0]
    location = f"{path}:{node.lineno}"
    if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
        yield Reference("*", "computed", location)
        return
    seen.add(arg)
    text = arg.value
    if text.startswith(".") and len(node.args) > 1:
        resolved = _relative(text, node.args[1], path)
        if resolved is None:
            yield Reference("*", "computed", location)
            return
        text = resolved
    for target in _names(text):
        yield Reference(target, "mock" if name == "patch" else "dynamic", location)


def _arguments(
    node: ast.List | ast.Tuple, path: str, seen: set[ast.Constant]
) -> Iterator[Reference]:
    for flag, arg in zip(node.elts, node.elts[1:], strict=False):
        if (
            isinstance(flag, ast.Constant)
            and flag.value == "-m"
            and isinstance(arg, ast.Constant)
            and isinstance(arg.value, str)
        ):
            seen.add(arg)
            for target in _names(arg.value):
                yield Reference(target, "command", f"{path}:{arg.lineno}")


def _strings(tree: ast.Module, path: str) -> Iterator[Reference]:
    seen: set[ast.Constant] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.args:
            name = ast.unparse(node.func).split(".")[-1]
            if name in _DYNAMIC:
                yield from _dynamic(node, name, path, seen)
        elif isinstance(node, ast.List | ast.Tuple):
            yield from _arguments(node, path, seen)
    yield from _literals(tree, path, seen)


def _literals(tree: ast.Module, path: str, seen: set[ast.Constant]) -> Iterator[Reference]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node not in seen:
            for target in _names(node.value):
                kind = (
                    "command"
                    if re.search(r"(?:-m|from|import)\s+scripts[. ]", node.value)
                    else "literal"
                )
                yield Reference(target, kind, f"{path}:{node.lineno}")


def python_references(path: str, tree: ast.Module) -> Iterator[Reference]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules = _imports(path, node)
        else:
            continue
        for module in modules:
            if module.startswith("scripts."):
                yield Reference(module, "import", f"{path}:{node.lineno}")
    yield from _strings(tree, path)


def text_references(path: str, text: str) -> Iterator[Reference]:
    if path.endswith(".md"):
        if path.startswith(
            ("docs/evaluations/", "docs/decisions/", "docs/migrations/", "docs/development/")
        ):
            return
        for _, line, value in _instruction_lines(path, text):
            for target in _names(value):
                yield Reference(target, "documented", f"{path}:{line}")
        return
    for line, value in enumerate(text.splitlines(), 1):
        if not value.lstrip().startswith("#"):
            for target in _names(value):
                yield Reference(target, "command", f"{path}:{line}")


def trace_pin(files: dict[str, bytes], roots: list[str]) -> dict[str, list[str]]:
    """Trace reachable provider modules only. Preserve one shortest path per caller."""
    modules = {module_name(path): path for path in files if path.endswith(".py")}
    queue = deque([name] for name in sorted(roots))
    traces = {}
    while queue:
        chain = queue.popleft()
        name = chain[-1]
        if name in traces:
            continue
        path = modules[name]
        traces[name] = chain
        refs = python_references(path, ast.parse(files[path], filename=path))
        for target in sorted(
            {
                ref.module
                for ref in refs
                if ref.module in modules and ref.kind in {"import", "dynamic", "command"}
            }
        ):
            queue.append([*chain, target])
    return traces


class Callers:
    """Keep actual uses, mentions and unresolved expressions separate from registry data."""

    def __init__(self) -> None:
        self.by_module: dict[str, set[Reference]] = defaultdict(set)
        self.computed: set[str] = set()

    def add(self, path: str, refs: Iterator[Reference]) -> None:
        for ref in refs:
            if ref.module == "*":
                self.computed.add(ref.location)
            elif ref.module != module_name(path):
                self.by_module[ref.module].add(ref)

    def evidence(self, module: str) -> dict[str, list[str]]:
        evidence = defaultdict(list)
        for ref in sorted(self.by_module[module]):
            if ref.kind == "documented":
                group = "documented-public"
            elif ref.kind == "literal":
                group = "mention"
            elif ref.location.startswith(("tests/", "harness/tests/")):
                group = "fixture"
            else:
                group = "runtime"
            evidence[group].append(f"{ref.location} ({ref.kind})")
        return dict(evidence)
