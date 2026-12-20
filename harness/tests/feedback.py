"""One pytest session per observation. Never schedule or retry a test."""

import hashlib
import json
import platform
import random
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from time import perf_counter

import pytest
from coverage import Coverage


def environment(root: Path) -> dict:
    """Separate edited checkouts, archives, toolchains and coverage instrumentation."""
    revision = "archive"
    if (root / ".git").exists():
        revision = subprocess.check_output(
            ["git", "rev-parse", "--verify", "HEAD"], cwd=root, text=True, timeout=5
        ).strip()
    inputs = hashlib.sha256()
    for path in (root / "pyproject.toml", root / "uv.lock"):
        inputs.update(path.read_bytes())
    for directory in ("tests", "harness", "scripts", "src"):
        for path in sorted((root / directory).rglob("*.py")):
            inputs.update(str(path.relative_to(root)).encode())
            inputs.update(hashlib.sha256(path.read_bytes()).digest())
    return {
        "revision": revision,
        "inputs": inputs.hexdigest(),
        "python": sys.version,
        "platform": [sys.platform, platform.release(), platform.machine()],
        "pytest": pytest.__version__,
        "coverage": Coverage.current() is not None,
    }


def record(
    path: Path,
    context: str,
    seed: int | None,
    seconds: float,
    exitcode: int,
    outcomes: dict[str, tuple[str, str]],
    complete: bool,
) -> list[str]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY, context TEXT, seed TEXT, seconds REAL, exitcode INTEGER, complete INTEGER)""")
        db.execute("""CREATE TABLE IF NOT EXISTS results (
            run INTEGER, test TEXT, outcome TEXT, phase TEXT, PRIMARY KEY (run, test))""")
        run = db.execute(
            "INSERT INTO runs (context, seed, seconds, exitcode, complete) VALUES (?, ?, ?, ?, ?)",
            (context, "default" if seed is None else str(seed), seconds, exitcode, complete),
        ).lastrowid
        db.executemany(
            "INSERT INTO results VALUES (?, ?, ?, ?)",
            ((run, test, *result) for test, result in outcomes.items()),
        )
        comparable = db.execute(
            "SELECT count(*) FROM runs WHERE context=? AND complete AND exitcode IN (0, 1)",
            (context,),
        ).fetchone()[0]
        inconsistent = db.execute(
            """
            SELECT test, sum(outcome='failed'), sum(outcome!='skipped'), sum(outcome='skipped'),
                   min(CASE WHEN outcome='failed' THEN run END)
            FROM results JOIN runs ON runs.id = results.run
            WHERE context=? AND complete AND exitcode IN (0, 1)
            GROUP BY test HAVING sum(outcome='failed') AND sum(outcome='passed')
            ORDER BY test
        """,
            (context,),
        )
        return [f"Unit run {run}, comparable complete runs: {comparable}"] + [
            f"{test}: {failed} failed / {executed} executed, {skips} skipped, first failure run {first}"
            for test, failed, executed, skips, first in inconsistent
        ]


class UnitFeedback:
    """Use pytest reports, including setup and teardown failures, at node-ID granularity."""

    def __init__(self, root: Path, seed: int | None):
        self.started = perf_counter()
        self.path = root / ".local/unit-feedback/history.sqlite3"
        self.environment = environment(root)
        self.seed = seed
        self.outcomes: dict[str, tuple[str, str]] = {}
        self.summary: list[str] = []

    def pytest_collection_finish(self, session) -> None:
        if any(item.get_closest_marker("integration") for item in session.items):
            raise pytest.UsageError('Unit feedback requires -m "not integration"')
        if any(
            item.get_closest_marker("enable_socket") or "socket_enabled" in item.fixturenames
            for item in session.items
        ):
            raise pytest.UsageError("Move socket-enabled tests to integration")
        self.environment["hypothesis_seed"] = session.config.getoption("--hypothesis-seed", None)
        if self.seed is not None:
            random.Random(self.seed).shuffle(session.items)
        self.selection = sorted(item.nodeid for item in session.items)

    def pytest_runtest_logreport(self, report) -> None:
        if self.outcomes.get(report.nodeid, (None,))[0] == "failed":
            return
        if report.failed or report.skipped or report.when == "call":
            self.outcomes[report.nodeid] = report.outcome, report.when

    def pytest_sessionfinish(self, session, exitstatus) -> None:
        if not self.outcomes:
            return
        seconds = perf_counter() - self.started
        selected = hashlib.sha256(json.dumps(self.selection).encode()).hexdigest()
        context = json.dumps(dict(self.environment, selection=selected), sort_keys=True)
        reference = "over" if seconds > 60 else "within"
        order = self.seed if self.seed is not None else "default"
        self.summary = [
            f"Units: {seconds:.2f}s ({reference} 60s advisory), order seed {order}, {self.path}",
            *record(
                self.path,
                context,
                self.seed,
                seconds,
                int(exitstatus),
                self.outcomes,
                sorted(self.outcomes) == self.selection,
            ),
        ]

    def pytest_terminal_summary(self, terminalreporter) -> None:
        for line in self.summary:
            terminalreporter.write_line(line)
