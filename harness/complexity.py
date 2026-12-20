"""Compare function complexity in tests and the harness to the reviewed Git base."""

import ast
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryFile

from cognitive_complexity.api import get_cognitive_complexity

from .native import run_tool
from .sprawl import InventoryUnavailable, base_source, reviewed_changes

CONFIG = Path(__file__).resolve().parents[1] / "pyproject.toml"
COGNITIVE_LIMIT = 15
type Scores = dict[tuple[str, str], tuple[int, int]]


def _ruff(source: bytes, path: Path) -> list[dict]:
    # Identical rules and logical filename for both revisions, even for fixture programs.
    with TemporaryFile() as stream:
        stream.write(source)
        stream.seek(0)
        result = run_tool(
            [
                str(Path(sys.executable).with_name("ruff")),
                "check",
                "--config",
                str(CONFIG),
                "--preview",
                "--select",
                "C901,PLR0915",
                "--ignore-noqa",
                "--no-cache",
                "--output-format=json",
                "--stdin-filename",
                str(path),
                "-",
            ],
            CONFIG.parent,
            stdin=stream,
            timeout=15,
        )
    if result.returncode not in (0, 1):
        raise InventoryUnavailable(result.stderr.decode(errors="replace"))
    return json.loads(result.stdout)


def _functions(
    tree: ast.AST, scope: str = ""
) -> Iterator[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    """Include nested scopes and distinguish repeated definitions in source order."""
    occurrences: Counter[str] = Counter()

    def visit(node: ast.AST) -> Iterator[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            name = scope + node.name
            occurrences[name] += 1
            if occurrences[name] > 1:
                name += f"[{occurrences[name]}]"
            if not isinstance(node, ast.ClassDef):
                yield name, node
            yield from _functions(node, name + ".")
        else:
            for child in ast.iter_child_nodes(node):
                yield from visit(child)

    for child in ast.iter_child_nodes(tree):
        yield from visit(child)


def _scores(source: bytes, path: Path) -> Scores:
    names: dict[int, str] = {}
    scores: Scores = {}
    for name, node in _functions(ast.parse(source, filename=str(path))):
        names[node.lineno] = name
        cognitive = get_cognitive_complexity(node)
        if cognitive > COGNITIVE_LIMIT:
            scores[name, "CCR001"] = cognitive, COGNITIVE_LIMIT
    for finding in _ruff(source, path):
        match = re.search(r"\((\d+) > (\d+)\)$", finding["message"])
        if not match or finding["code"] not in ("C901", "PLR0915"):
            raise InventoryUnavailable(f"{path}: unexpected Ruff diagnostic {finding['message']}")
        name = names.get(finding["location"]["row"])
        if name is None:
            raise InventoryUnavailable(f"{path}: cannot locate Ruff diagnostic in source")
        scores[name, finding["code"]] = int(match[1]), int(match[2])
    return scores


def regressions(root: Path) -> list[str]:
    """Only the same qualified function can keep a previously reviewed excess."""
    _, changes = reviewed_changes(root, "tests", "harness")
    errors = []
    for name, blob in sorted(changes.items()):
        path = root / name
        if path.suffix != ".py":
            continue
        if path.is_symlink() or not path.is_file():
            raise InventoryUnavailable(f"{name}: expected a regular test source")
        current = _scores(path.read_bytes(), path)
        if not current:
            continue
        previous = _scores(base_source(root, blob), path) if blob else {}
        for key, (score, limit) in sorted(current.items()):
            allowed, _ = previous.get(key, (limit, limit))
            if score > allowed:
                function, code = key
                errors.append(f"{name}: {function} {code} ({score} > {allowed}, limit {limit})")
    return errors


if __name__ == "__main__":
    try:
        problems = regressions(Path.cwd())
    except (
        InventoryUnavailable,
        OSError,
        SyntaxError,
        ValueError,
        subprocess.TimeoutExpired,
    ) as exc:
        sys.exit(f"Test complexity comparison incomplete: {exc}")
    if problems:
        sys.exit("\n".join(problems))
