"""Generate the compatibility inventory from reviewed roots and the current Git surface."""

import ast
import io
import json
import re
import sys
import tarfile
from collections import Counter
from pathlib import Path
from typing import Any

from .adapter_history import Snapshot
from .callers import Callers, module_name, python_references, text_references, trace_pin
from .sprawl import InventoryUnavailable, Surface, _git_bytes, _working_tree

type Record = dict[str, Any]


def _archive(root: Path, revision: str, *paths: str) -> dict[str, bytes]:
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("adapter history requires full Git revisions")
    data = _git_bytes(root, "archive", "--format=tar", revision, "--", *paths)
    result = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for member in archive:
            if member.isfile():
                stream = archive.extractfile(member)
                if stream is None:
                    raise ValueError(f"unreadable archive member {member.name}")
                result[member.name] = stream.read()
    return result


def _family(targets: list[str], families: Record) -> list[str]:
    return sorted(
        name
        for name, policy in families.items()
        if any(
            target == prefix or target.startswith(prefix + ".")
            for target in targets
            for prefix in policy["prefixes"]
        )
    )


def _status(current: str | None, registered: str | None, ambiguous: bool) -> str:
    if current is None:
        return "removed"
    if not current or ambiguous:
        return "ambiguous"
    if registered is None:
        return "added"
    return "matched" if current == registered else "changed"


def _use(evidence: Record, paths: Record) -> list[str]:
    use = [key for key in ("documented-public", "runtime") if key in evidence]
    if not use:
        use.append("fixture-only" if "fixture" in evidence else "unknown")
    if paths:
        use.append("historically-pinned")
    return use


def _routes(surface: Surface, callers: Callers, pins: Record, policies: Record) -> Record:
    registered = surface.inventory["routes"]
    result = {}
    for path in sorted(registered.keys() | surface.routes.keys()):
        name = module_name(path)
        current = surface.routes.get(path)
        targets = (current or registered.get(path, "")).split()
        families = _family(targets, policies)
        evidence = callers.evidence(name)
        paths = {pin: graph[name] for pin, graph in pins.items() if name in graph}
        result[name] = {
            "status": _status(
                current, registered.get(path), len(families) != 1 or path in surface.ambiguous
            ),
            "family": families[0] if len(families) == 1 else None,
            "replacement": targets,
            "registered": registered.get(path, "").split(),
            "role": surface.inventory["python"].get(path, "command")
            if path in surface.runnable
            else "import-only",
            "identity": "module-alias" if path in surface.aliases else "forwarding",
            "use": _use(evidence, paths),
            "callers": evidence,
            "pins": paths,
        }
        if not current:
            result[name].update(role=None, identity=None, replacement=[])
    return result


def _scan(root: Path, surface: Surface, current: Snapshot) -> Callers:
    callers = Callers()
    files = _working_tree(root)
    for name in sorted(files):
        path = root / name
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
            continue
        surface.inspect(path, name)
        if name.endswith((".py", ".md")):
            current.add(name, path.read_bytes())
        if name.endswith(".py"):
            callers.add(name, python_references(name, ast.parse(path.read_bytes(), filename=name)))
        elif path.suffix in {".md", ".sh", ".bash", ".just", ".yaml", ".yml"} or path.name in {
            "Makefile",
            "justfile",
            "edit",
            "commit",
        }:
            callers.add(name, text_references(name, path.read_text()))
    surface.entries.intersection_update(files)
    return callers


def inventory(root: Path, manifest: Record) -> Record:
    policy = manifest["adapters"]
    surface = Surface(manifest["inventory"], manifest["compatibility"])
    baseline, current = Snapshot(), Snapshot()
    for name, data in _archive(root, policy["baseline"]).items():
        baseline.add(name, data)
    callers = _scan(root, surface, current)
    pins = {
        key: trace_pin(_archive(root, pin["provider"], "scripts"), pin["roots"])
        for key, pin in policy["pins"].items()
    }
    for path in current.roles:
        surface.routes.setdefault(path, "")
    routes = _routes(surface, callers, pins, policy["families"])
    families = {}
    for family, spec in policy["families"].items():
        if not spec["owner"] or not spec["exit_test"]:
            raise ValueError(f"incomplete family policy: {family}")
        families[family] = {
            **spec,
            "routes": sorted(name for name, row in routes.items() if row["family"] == family),
        }
    return {
        "routes": routes,
        "policy": {**policy, "families": families},
        "surface": surface.metrics(),
        "comparison": baseline.compare(current),
        "files": {
            "fixtures": sorted(surface.fixtures & surface.runnable),
            "commands": sorted(surface.routes.keys() & surface.runnable),
            "entries": sorted(surface.entries),
            "workers": sorted(
                path
                for path in surface.runnable
                if surface.inventory["python"].get(path) == "worker"
            ),
            "module_aliases": sorted(surface.aliases),
            "import_only": sorted(surface.routes.keys() - surface.runnable),
            "implementations": sorted(
                {v for targets in surface.routes.values() for v in targets.split()}
            ),
            "libraries": sorted(surface.shell - surface.inventory["executable"].keys()),
            "generated": sorted(surface.generated),
        },
        "computed": sorted(callers.computed),
        "status": dict(Counter(row["status"] for row in routes.values())),
    }


def report(root: Path, manifest: Record) -> int:
    try:
        data = inventory(root, manifest)
    except (
        InventoryUnavailable,
        KeyError,
        ValueError,
        OSError,
        SyntaxError,
        tarfile.TarError,
    ) as error:
        print(f"adapters: incomplete evidence: {error}", file=sys.stderr)
        return 2
    print(json.dumps(data, sort_keys=True, indent=2))
    return int(bool(data["status"].keys() - {"matched"}))
