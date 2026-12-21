"""Validate Markdown paths and heading anchors offline."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
from markdown_it.token import Token

# Keep these pattern exports for callers of the legacy adapter.
LINK = re.compile(r"(?<!!)\[[^\]]+\]\((<[^>]+>|[^)\s]+)(?:\s+[^)]*)?\)")
REFERENCE = re.compile(r"^\s*\[[^\]]+\]:\s*(<[^>]+>|\S+)", re.MULTILINE)
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")

IGNORED_DIRECTORIES = {
    ".git",
    ".local",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "node_modules",
}
EXTERNAL_SCHEMES = {"http", "https", "mailto"}
_SHELL_LANGUAGES = {
    "bash",
    "sh",
    "shell",
    "zsh",
    "ksh",
    "dash",
    "fish",
    "shell-session",
    "console",
}


class _DocumentationParser(MarkdownIt):
    """Parse link destinations for the offline checker."""

    def normalizeLink(self, url: str) -> str:
        """Keep the original destination spelling in diagnostics."""
        return url

    def validateLink(self, url: str) -> bool:
        """Let the repository's URL policy inspect every scheme."""
        return True


_MARKDOWN = _DocumentationParser(
    "commonmark", {"inline_definitions": True, "store_labels": True}
).enable(["table", "strikethrough"])


class ShellFenceRole(StrEnum):
    """Identify the purpose of a documented shell fence."""

    EXAMPLE = "example"
    ARCHIVED = "archived"
    OPERATION = "operation"


@dataclass(frozen=True)
class ShellFence:
    """Store shell text and its inclusive one-based line range."""

    language: str
    role: ShellFenceRole
    start_line: int
    end_line: int
    text: str


def markdown_files(root: Path) -> list[Path]:
    """Return sorted Markdown paths inside the checkout."""
    repository = root.resolve()
    return sorted(
        path
        for path in root.rglob("*.md")
        if not any(part in IGNORED_DIRECTORIES for part in path.relative_to(root).parts)
        and path.resolve().is_relative_to(repository)
    )


def runbook_fences(name: str, text: str) -> list[ShellFence]:
    """Apply the same historical boundaries to inventory and command checks."""
    archived = name == "docs/local-kind-opentofu.md"
    default = ShellFenceRole.ARCHIVED if archived else ShellFenceRole.OPERATION
    return shell_fences(text, default_role=default)


def shell_fences(text: str, *, default_role: ShellFenceRole) -> list[ShellFence]:
    """Return shell fence text and locations for the offline inventory.

    The caller supplies a default role. A fence can override it with a
    role after its language, such as `bash example`.
    """
    roles = {role.value: role for role in ShellFenceRole}
    fences: list[ShellFence] = []
    for token in _MARKDOWN.parse(text):
        if token.type != "fence" or token.map is None:
            continue
        info = token.info.lower().split(maxsplit=1)
        if not info:
            continue
        language = info[0]
        role = roles.get(info[1], default_role) if len(info) == 2 else default_role
        if language in _SHELL_LANGUAGES:
            start, end = token.map
            fences.append(
                ShellFence(
                    language,
                    role,
                    start + 1,
                    end,
                    token.content,
                )
            )
    return fences


# Keep escapes and entities distinct from literal issue references.
_PROSE = MarkdownIt("commonmark").disable("text_join")


def prose_segments(text: str) -> Iterator[str]:
    """Join formatted prose within a block, keeping code out of issue references."""
    for token in _PROSE.parse(text):
        if token.type != "inline":
            continue
        parts: list[str] = []
        in_code = False
        for child in token.children or ():
            if child.type == "html_inline":
                if re.match(r"<code(?:\s|>)", child.content, re.IGNORECASE):
                    in_code = True
                elif re.fullmatch(r"</code\s*>", child.content, re.IGNORECASE):
                    in_code = False
                parts.append("\0")
            elif in_code:
                continue
            elif child.type == "text":
                parts.append(child.content)
            elif child.type in {"softbreak", "hardbreak"}:
                parts.append(" ")
            elif child.type in {"code_inline", "text_special", "image"}:
                parts.append("\0")
        yield "".join(parts)


def table_rows(
    text: str, *, heading: str | None = None, include_headers: bool = False
) -> Iterator[list[Token]]:
    """Yield inline table cells, optionally scoped to one Markdown heading."""
    cells: list[Token] = []
    selected = heading is None
    in_table = False
    tokens = iter(_MARKDOWN.parse(text))
    for token in tokens:
        if heading is not None and token.type == "heading_open":
            selected = next(tokens).content == heading
        elif token.type == ("table_open" if include_headers else "tbody_open"):
            in_table = selected
        elif token.type == "table_close":
            in_table = False
        elif in_table and token.type == "inline":
            cells.append(token)
        elif in_table and token.type == "tr_close":
            yield cells
            cells = []


def inline_code(text: str) -> Iterator[str]:
    """Read command examples without treating fenced history as current prose."""
    for token in _MARKDOWN.parse(text):
        for child in token.children or ():
            if child.type == "code_inline":
                yield child.content


def visible_lines(text: str) -> list[str]:
    """Blank code blocks while preserving the input line numbers."""
    lines = text.splitlines()
    for token in _MARKDOWN.parse(text):
        if token.type in {"fence", "code_block"} and token.map is not None:
            start, end = token.map
            lines[start:end] = [""] * (end - start)
    return lines


def _heading_text(tokens: list[Token]) -> Iterator[str]:
    for token in tokens:
        if token.type in {"text", "code_inline"}:
            yield token.content
        elif token.type in {"softbreak", "hardbreak"}:
            yield " "
        elif token.children:
            yield from _heading_text(token.children)


def _heading_anchors(tokens: list[Token]) -> set[str]:
    counts: dict[str, int] = {}
    anchors: set[str] = set()
    for heading, inline in pairwise(tokens):
        if heading.type != "heading_open":
            continue
        name = "".join(_heading_text(inline.children or [])).strip().lower()
        name = re.sub(r"[^\w\- ]", "", name)
        name = re.sub(r"[\s-]+", "-", name).strip("-")
        count = counts.get(name, 0)
        anchor = name if count == 0 else f"{name}-{count}"
        while anchor in anchors:
            count += 1
            anchor = f"{name}-{count}"
        counts[name] = count + 1
        anchors.add(anchor)
    return anchors


def heading_anchors(text: str) -> set[str]:
    """Return GitHub-style anchors for Markdown headings.

    Repeated headings receive numeric suffixes.

    >>> sorted(heading_anchors("# Review\\n## Review"))
    ['review', 'review-1']
    """
    return _heading_anchors(_MARKDOWN.parse(text))


def _link_targets(tokens: list[Token]) -> Iterator[str]:
    for token in tokens:
        if token.type == "definition":
            yield token.meta["url"]
        for child in token.children or []:
            # Check each definition once, including unused definitions.
            if child.type == "link_open" and "label" not in child.meta:
                target = child.attrGet("href")
                if isinstance(target, str):
                    yield target


def _link_error(
    repository: Path, document: Path, target: str, anchors: dict[Path, set[str]]
) -> str | None:
    try:
        parsed = urlsplit(target)
    except ValueError:
        return "unsupported link"
    if parsed.scheme.lower() in EXTERNAL_SCHEMES:
        return None
    if parsed.scheme or target.startswith(("/", "\\")) or PureWindowsPath(target).is_absolute():
        return "unsupported link"
    path = unquote(parsed.path)
    resolved = (document.parent / path).resolve() if path else document
    if not resolved.is_relative_to(repository):
        return "link escapes repository"
    if not resolved.is_file():
        return "missing link target"
    fragment = unquote(parsed.fragment)
    if fragment:
        if resolved not in anchors:
            anchors[resolved] = heading_anchors(resolved.read_text(encoding="utf-8"))
        if fragment not in anchors[resolved]:
            return "missing heading anchor"
    return None


def validate_links(root: Path) -> list[str]:
    """Check Markdown links within a checkout.

    Accept HTTP, HTTPS, and mailto links without network access.

    Returns:
        Diagnostics for broken, escaping, or unsupported links. Each
        diagnostic identifies its source document relative to root.
    """
    repository = root.resolve()
    errors: list[str] = []
    anchors: dict[Path, set[str]] = {}
    for document in markdown_files(repository):
        tokens = _MARKDOWN.parse(document.read_text(encoding="utf-8"))
        anchors[document.resolve()] = _heading_anchors(tokens)
        for target in _link_targets(tokens):
            if error := _link_error(repository, document, target, anchors):
                errors.append(f"{document.relative_to(repository)}: {error} {target!r}")
    return errors


def main() -> int:
    """Check Markdown in the checkout that contains this module.

    Print diagnostics to stdout. Return 1 if any links are invalid
    or 0 after reporting success.
    """
    errors = validate_links(Path(__file__).resolve().parents[1])
    for error in errors:
        print(error)
    if errors:
        return 1
    print("Validated local Markdown links and anchors.")
    return 0


def current_instructions(root: Path) -> Iterator[tuple[str, int, str]]:
    """Yield located guide prose, inline code and active shell examples.

    Decisions, import maps and measurements describe their own revisions.
    Keep link destinations and comments out of the executable examples.
    """
    for path in markdown_files(root):
        name = path.relative_to(root).as_posix()
        if name.startswith(("docs/evaluations/", "docs/migrations/", "docs/decisions/")):
            continue
        if not (
            name.startswith("docs/")
            or name in {"README.md", "CONTRIBUTING.md", "harness/README.md"}
        ):
            continue
        text = path.read_text(encoding="utf-8")
        yield from _instruction_lines(name, text)


def _instruction_lines(name: str, text: str) -> Iterator[tuple[str, int, str]]:
    for token in _MARKDOWN.parse(text):
        if token.type != "inline" or not token.map:
            continue
        content = "".join(
            "\n" if part.type in {"softbreak", "hardbreak"} else part.content
            for part in token.children or ()
            if part.type in {"text", "code_inline", "softbreak", "hardbreak"}
        )
        yield from _prose_lines(name, token.map[0] + 1, content)
    for fence in runbook_fences(name, text):
        if fence.role == ShellFenceRole.OPERATION:
            for line, value in enumerate(fence.text.splitlines(), fence.start_line + 1):
                yield name, line, value


def _prose_lines(name: str, start: int, content: str) -> Iterator[tuple[str, int, str]]:
    """Include a soft-wrapped version with its tool while retaining source positions."""
    lines = content.splitlines()
    for index, value in enumerate(lines):
        line = start + index
        if index + 1 < len(lines) and re.match(r"v?[0-9]+[.][0-9]+", lines[index + 1]):
            value += " " + lines[index + 1].split()[0]
        yield name, line, value
