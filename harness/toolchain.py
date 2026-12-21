"""Compare live setup instructions and hosted staging with the native pins."""

import re
from collections.abc import Iterable, Iterator
from pathlib import Path

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from .doctor import tool_versions
from .hosted_fixtures import staged_releases

_PILOT = Path("clusters/local-kind/iac-pilot")
_VERSION = r"[0-9]+(?:\.[0-9]+){1,2}"
_TOOL = re.compile(
    rf"\b(kind provider|kind|opentofu|just|helm|kubectl|kustomize|uv|python)"
    rf"(?:\s+(?:(?:install|version)\s+)?|==|-)v?({_VERSION})\b",
    re.I,
)
_ACTIONS = {
    "actions/setup-python": ("python-version-file", "python"),
    "astral-sh/setup-uv": ("version", "uv"),
    "azure/setup-helm": ("version", "helm"),
    "opentofu/setup-opentofu": ("tofu_version", "opentofu"),
}


def _pin(path: Path, pattern: str) -> str:
    pins = re.findall(pattern, path.read_text(encoding="utf-8"), re.M)
    if len(pins) != 1:
        raise ValueError(f"{path}: expected one exact tool version")
    return pins[0]


def _owners(root: Path) -> dict[str, str]:
    pilot = root / _PILOT
    pins = tool_versions(root)
    pins["kind"] = yaml.safe_load(
        (root / "clusters/local-kind/minimal-demo/profile.yaml").read_text()
    )["kindVersion"]
    if not re.fullmatch(r"v[0-9]+[.][0-9]+[.][0-9]+", pins["kind"]):
        raise ValueError("invalid minimal-demo/profile.yaml kindVersion")
    pins["just"] = _pin(
        pilot / "just-linux-amd64.sha256",
        rf"^[0-9a-f]{{64}}  just-({_VERSION})-x86_64-unknown-linux-musl\.tar\.gz$",
    )
    pins["opentofu"] = _pin(pilot / "main.tf", rf'^\s*required_version\s*=\s*"= ({_VERSION})"')
    pins["kind provider"] = _pin(
        pilot / ".terraform.lock.hcl",
        rf'provider "registry\.terraform\.io/elioseverojunior/kind"\s*\{{\s*version\s*=\s*"({_VERSION})"',
    )
    return pins


def _mapping(node: Node | None) -> dict[str, Node]:
    if not isinstance(node, MappingNode):
        return {}
    return {key.value: value for key, value in node.value if isinstance(key, ScalarNode)}


def _setup_steps(node: Node) -> Iterator[dict[str, Node]]:
    workflow = _mapping(node)
    for job in [*_mapping(workflow.get("jobs")).values(), workflow.get("runs")]:
        steps = _mapping(job).get("steps")
        if isinstance(steps, SequenceNode):
            for item in steps.value:
                step = _mapping(item)
                if "uses" in step:
                    yield step


def _workflow(path: Path, pins: dict[str, str]) -> Iterator[str]:
    document = yaml.compose(path.read_text(encoding="utf-8"), Loader=yaml.SafeLoader)
    if document is None:
        raise ValueError(f"{path}: empty workflow")
    for step in _setup_steps(document):
        uses = step["uses"]
        action = str(uses.value).partition("@")[0]
        if action not in _ACTIONS:
            continue
        key, tool = _ACTIONS[action]
        options = _mapping(step.get("with"))
        value = options.get(key, uses)
        expected = ".python-version" if tool == "python" else pins[tool]
        if value.value != expected:
            yield f"{value.start_mark.line + 1}: {action} requires {key}: {expected}"
        if tool == "python" and "python-version" in options:
            yield f"{options['python-version'].start_mark.line + 1}: remove python-version overriding .python-version"


def _staging(root: Path, pins: dict[str, str]) -> Iterator[str]:
    for tool, (url, filename) in staged_releases().items():
        version = pins[tool]
        tag = "v" + version if tool == "kind provider" else version
        if f"/{tag}/" not in url or not url.endswith("/" + filename):
            yield f"harness/hosted_fixtures.py: {tool} staging must use {tag}"
        if tool in {"just", "kind provider"} and not re.search(
            rf"[-_]{re.escape(version)}[-_]", filename
        ):
            yield f"harness/hosted_fixtures.py: {tool} archive must use {version}"
    paths = (root / ".github/workflows").glob("*.y*ml")
    for path in [*paths, root / ".github/actions/setup-pinned-opentofu/action.yml"]:
        for error in _workflow(path, pins):
            yield f"{path.relative_to(root)}:{error}"


def check_tools(root: Path, lines: Iterable[tuple[str, int, str]]) -> list[str]:
    """Report differences without invoking a tool, a workflow or a guide."""
    try:
        pins = _owners(root)
        errors = list(_staging(root, pins))
        for name, line, text in lines:
            for match in _TOOL.finditer(text):
                tool, version = match.groups()
                expected = pins[tool.lower()]
                if version != expected.removeprefix("v"):
                    errors.append(f"{name}:{line}: {tool} {version} differs from {expected}")
        return errors
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as exc:
        return [f"toolchain: check .python-version, pyproject.toml and staging inputs: {exc}"]
