"""Checkout Import Linter contract for pytest and unittest discovery names."""

import tomllib
from pathlib import Path

from importlinter import Contract, ContractCheck, output


def _module(path: Path) -> str:
    return ".".join(path.with_suffix("").parts).removesuffix(".__init__")


def _replays() -> set[str]:
    with Path("harness/manifest.toml").open("rb") as stream:
        modules = tomllib.load(stream)["inventory"]["python"]
    return {
        _module(Path(path)) for path, role in modules.items() if role == "installation-replay"
    } | {"harness.tests.fixtures.installation.discovery"}


def _discovery() -> tuple[set[str], set[str]]:
    modules = set()
    suites = set()
    for directory in ("tests", "harness/tests"):
        for path in Path(directory).rglob("*.py"):
            name = _module(path)
            modules.add(name)
            if path.match("test*.py") or path.match("*_test.py"):
                suites.add(name)
                # Provider unittest discovery adds tests/ to sys.path.
                if directory == "tests":
                    suites.add(name.removeprefix("tests."))
    return modules, suites


class SuiteIndependence(Contract):
    """Check helper imports including transitive paths through allowed replays."""

    def check(self, graph, verbose: bool) -> ContractCheck:
        replays = _replays()
        modules, suites = _discovery()
        failures = [
            f"{name} missing from import graph. Check package markers."
            for name in sorted(modules - graph.modules)
        ]
        for suite in sorted(suites & graph.modules):
            for importer in sorted(graph.find_downstream_modules(suite)):
                if importer in suites or importer in replays:
                    continue
                chain = graph.find_shortest_chain(importer, suite)
                failures.append(" -> ".join(chain))
        return ContractCheck(kept=not failures, metadata={"failures": failures})

    def render_broken_contract(self, check: ContractCheck) -> None:
        for failure in check.metadata["failures"]:
            output.print_error(failure)
