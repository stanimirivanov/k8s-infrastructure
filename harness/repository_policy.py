"""
Check local engineering policy that CI and contributors must agree on.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from .check_docs import (
    current_instructions,
    inline_code,
    markdown_files,
    prose_segments,
    table_rows,
    validate_links,
    visible_lines,
)
from .references import check_references
from .toolchain import check_tools

ROOT = Path(__file__).resolve().parents[1]
ISSUE_HEADINGS = ("Goal", "Scope", "Dependencies", "Acceptance criteria", "Verification")
PR_HEADINGS = ("Summary", "Evidence", "Merge Danger")
ADR_NAME = re.compile(r"^(\d{4})-[a-z0-9-]+\.md$")
ADR_HEADING = re.compile(r"^# ADR[- ](\d{4}):\s+\S")
METADATA = re.compile(r"^- ([A-Za-z][A-Za-z ]+):\s*(.*)$", re.MULTILINE)


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def check_documentation(root: Path) -> list[str]:
    """Check links and the placement of required guide summaries."""
    errors = validate_links(root)
    for path in markdown_files(root):
        relative = _relative(root, path)
        if relative.startswith(".github/"):
            continue
        visible = "\n".join(visible_lines(path.read_text(encoding="utf-8")))
        words = len(re.findall(r"\b\w+\b", visible))
        sections = len(re.findall(r"^##\s+", visible, re.MULTILINE))
        selective = relative.startswith("docs/") and any(
            part in relative.lower()
            for part in (
                "architecture",
                "migration",
                "security",
                "harness",
                "local-kind",
                "local-argocd",
            )
        )
        if words >= 800 or sections > 5 or selective:
            first_section = re.search(r"^##\s+(.+?)\s*$", visible, re.MULTILINE)
            if first_section is None or first_section.group(1) != "TL;DR":
                errors.append(f"{relative}: first section of a long guide must be ## TL;DR")
    return errors


def check_templates(root: Path) -> list[str]:
    """Check required templates, their sections, and identity."""
    errors: list[str] = []
    for name, expected in (
        (".github/ISSUE_TEMPLATE/work-item.md", ISSUE_HEADINGS),
        (".github/PULL_REQUEST_TEMPLATE.md", PR_HEADINGS),
    ):
        path = root / name
        if not path.is_file():
            errors.append(f"{name}: required template is missing")
            continue
        text = path.read_text(encoding="utf-8")
        actual = tuple(re.findall(r"^##\s+(.+?)\s*$", "\n".join(visible_lines(text)), re.MULTILINE))
        if any(heading not in actual for heading in expected):
            errors.append(f"{name}: required skill sections are missing")
        if (
            name.startswith(".github/ISSUE_TEMPLATE/")
            and "**Repository:** k8s-infrastructure" not in text
        ):
            errors.append(f"{name}: repository identity is missing")
    return errors


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, dict) else {}


def check_pr_event(event: Mapping[str, object]) -> list[str]:
    """Check a local GitHub event for a visible closing issue reference.

    Return an empty list for accepted events, including Dependabot
    pull requests. Return diagnostics for missing pull request data
    or an absent closing reference in a human pull request.
    """
    request = _mapping(event.get("pull_request"))
    if not request:
        return ["pull_request: event payload is missing pull_request"]
    author = _mapping(request.get("user")).get("login")
    if author == "dependabot[bot]":
        return []

    body = request.get("body")
    # Shared infrastructure pull requests may close consumer issues.
    closing = re.compile(
        r"\b(?:closes?|fix(?:es)?|resolves?)\s+"
        r"(?:#[1-9][0-9]*|[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*|"
        r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/[1-9][0-9]*)"
        r"(?=$|[\s.,;:)])",
        re.IGNORECASE,
    )
    if not isinstance(body, str) or not any(closing.search(part) for part in prose_segments(body)):
        return ["pull_request.body: include a visible closing issue reference"]
    return []


def _decision_index(text: str) -> Counter[tuple[str, str, str]]:
    """Compare rendered index links, numbers and statuses with their records."""
    entries: Counter[tuple[str, str, str]] = Counter()
    for cells in table_rows(text):
        if len(cells) < 2:
            continue
        children = cells[0].children or []
        if [child.type for child in children] == ["link_open", "text", "link_close"] and children[
            1
        ].content.isdecimal():
            entries[str(children[0].attrGet("href")), children[1].content, cells[1].content] += 1
    return entries


def _current_plan_example(text: str) -> bool:
    """Reserve profile and intent arguments for the revision-bound legacy guide."""
    commands = [code.split() for code in inline_code(text)]
    expected = ["just", "kind", "plan", "TARGET", "ENVIRONMENT"]
    return expected in commands and all(
        command in (expected, ["just", "plan", "TARGET", "ENVIRONMENT"])
        for command in commands
        if command[:3] == expected[:3] or command[:2] == ["just", "plan"]
    )


def check_adrs(root: Path) -> list[str]:
    """Report invalid ADR numbering, metadata, or index entries."""
    directory = root / "docs/decisions"
    index = directory / "README.md"
    if not index.is_file():
        return ["docs/decisions/README.md: ADR index is missing"]
    indexed = _decision_index(index.read_text(encoding="utf-8"))
    errors: list[str] = []
    numbers: list[int] = []
    for path in sorted(directory.glob("*.md")):
        if path == index:
            continue
        relative = _relative(root, path)
        match = ADR_NAME.fullmatch(path.name)
        if match is None:
            errors.append(f"{relative}: ADR filename must start with four digits")
            continue
        number = int(match.group(1))
        numbers.append(number)
        text = path.read_text(encoding="utf-8")
        heading = ADR_HEADING.match(text)
        if heading is None or int(heading.group(1)) != number:
            errors.append(f"{relative}: ADR heading must match its filename number")
        metadata = dict(METADATA.findall(text))
        for required in ("Status", "Date"):
            if not metadata.get(required):
                errors.append(f"{relative}: {required} metadata is missing")
        milestone = metadata.get("Milestone")
        if milestone and not re.fullmatch(r"M\d{2} — .+", milestone):
            errors.append(f"{relative}: milestone must use MNN — Outcome")
        key = (path.name, match.group(1), metadata.get("Status", ""))
        if indexed.pop(key, 0) != 1:
            errors.append(
                f"docs/decisions/README.md: {path.name} is not indexed exactly once with its number and status"
            )
        if number == 14 and not _current_plan_example(text):
            errors.append(f"{relative}: document just kind plan TARGET ENVIRONMENT")
    for filename, number_text, status in indexed:
        errors.append(
            f"docs/decisions/README.md: unexpected ADR entry {number_text} {filename} {status}"
        )
    if numbers and numbers != list(range(1, max(numbers) + 1)):
        errors.append("docs/decisions/README.md: ADR numbers must be consecutive from 0001")
    return errors


def check_repository(root: Path) -> list[str]:
    """Return sorted, deduplicated diagnostics for the checkout.

    Check required files, documentation, templates, and ADRs.
    """
    root = root.resolve()
    errors: list[str] = []
    for required in (
        "uv.lock",
        "docs/README.md",
        "docs/development/harness.md",
        "docs/development/dependency-policy.md",
    ):
        if not (root / required).is_file():
            errors.append(f"{required}: required repository guidance or lock is missing")
    errors.extend(check_documentation(root))
    lines = list(current_instructions(root))
    errors.extend(check_tools(root, lines))
    errors.extend(check_references(root, lines))
    errors.extend(check_templates(root))
    errors.extend(check_adrs(root))
    return sorted(set(errors))


def main(argv: list[str] | None = None) -> int:
    """Check repository policy and report results to stdout.

    Args:
        argv: Arguments without the program name. Use the process
            arguments when this is None. The PR event option reads
            the local file named by GITHUB_EVENT_PATH.

    Returns:
        Zero when all requested checks pass or 1 for any violation.

    Raises:
        SystemExit: If argument parsing prints help or rejects input.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pr-event",
        action="store_true",
        help="also validate the pull request payload at GITHUB_EVENT_PATH",
    )
    arguments = parser.parse_args(argv)
    errors = check_repository(ROOT)
    if arguments.pr_event:
        event_path = os.environ.get("GITHUB_EVENT_PATH")
        if not event_path:
            errors.append("GITHUB_EVENT_PATH: missing pull-request event path")
        else:
            try:
                event = json.loads(Path(event_path).read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                errors.append(f"GITHUB_EVENT_PATH: cannot read pull-request event: {error}")
            else:
                if isinstance(event, dict):
                    errors.extend(check_pr_event(event))
                else:
                    errors.append("GITHUB_EVENT_PATH: event must be a JSON object")
    for error in errors:
        print(error)
    if errors:
        print(f"repository-policy: found {len(errors)} violation(s)")
        return 1
    print("repository-policy: repository policy checks passed")
    return 0
