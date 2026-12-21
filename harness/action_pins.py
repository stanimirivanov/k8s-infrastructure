"""Inspect YAML source positions without resolving or executing a hosted action."""

import re
from collections.abc import Iterator
from pathlib import PurePosixPath
from typing import Any

import yaml
from yaml.nodes import Node, ScalarNode

from .toolchain import _mapping, _setup_steps

_COMMIT = re.compile(r"[\w-]+/[\w.-]+(?:/[\w.-]+)*@[0-9a-fA-F]{40}", re.ASCII)
_RELEASE = re.compile(r"[ \t]+#[ \t]+v?\d+\.\d+\.\d+(?:-[\w.-]+)?[ \t]*")
_IMAGE = re.compile(r"(?:[\w.-]+(?::\d+)?/)*[\w.-]+(?::[\w.-]+)?@sha256:[0-9a-f]{64}", re.ASCII)


def _problem(ref: Node, source: str, image: bool) -> str | None:
    if not isinstance(ref, ScalarNode) or ref.tag != "tag:yaml.org,2002:str":
        return "expected a literal action reference"
    value = ref.value
    path = PurePosixPath(value)
    if ".." in path.parts or path.is_absolute():
        return "expected a repository-relative path"
    if image or value.startswith("docker://"):
        if image and path.name == "Dockerfile" and ":" not in value:
            return None
        if _IMAGE.fullmatch(value.removeprefix("docker://")):
            return None
        return "expected an immutable image digest (@sha256)"
    if re.fullmatch(r"\./[\w.-]+(?:/[\w.-]+)*", value):
        return None
    if not _COMMIT.fullmatch(value):
        return "expected a full commit SHA (40 hex characters)"
    tail = source[ref.end_mark.index :].partition("\n")[0]
    if ref.start_mark.line != ref.end_mark.line or not _RELEASE.fullmatch(tail):
        return "expected a same-line release comment (# v1.2.3)"
    return None


def _references(document: Node) -> Iterator[tuple[Node, bool]]:
    root = _mapping(document)
    for job in _mapping(root.get("jobs")).values():
        fields = _mapping(job)
        if "uses" in fields:
            yield fields["uses"], False
    for step in _setup_steps(document):
        yield step["uses"], False
    runs = _mapping(root.get("runs"))
    if runs.get("using") and runs["using"].value == "docker":
        yield runs["image"], True


def load_actions(source: str) -> tuple[dict[str, Any], list[str]]:
    """Use one safe YAML parse for source checks and semantic wiring."""
    loader = yaml.SafeLoader(source)
    try:
        node = loader.get_single_node()
        if node is None:
            raise ValueError("empty workflow or action")
        document = loader.construct_document(node)
        findings = []
        for ref, image in _references(node):
            if problem := _problem(ref, source, image):
                findings.append(f"line {ref.start_mark.line + 1}: {problem}")
        return document, findings
    finally:
        loader.dispose()
