"""Keep host tooling out of declarative cluster inputs."""

import json
import re
import stat
from pathlib import Path

# Temporary paths from #105 and #250. Remove with their callers by #326.
_REGISTERED = "clusters/local-kind/registered-kind/"
_LEGACY = {
    _REGISTERED + name
    for name in (
        "adapter.just",
        "mod.just",
        "run.sh",
        "lib/apply.sh",
        "lib/argocd.sh",
        "lib/plans.sh",
        "lib/registration.sh",
        "lib/teardown.sh",
        "lib/validate_declaration.py",
    )
}
_FORMATS = {".yaml", ".yml", ".json", ".tf", ".tofu", ".tfvars", ".hcl", ".sha256"}


# HCL remains subject to native fmt, validate and plan tests. These are
# conservative host execution markers, not an HCL evaluator.
_HOST_HOOK = re.compile(
    r'\b(?:provisioner\s+"?(?:local-exec|remote-exec|file)\b|data\s+"?external\b)'
)


def _yaml_violation(path: Path, text: str) -> str | None:
    from yaml import YAMLError, safe_load_all

    if path.stem.lower().split(".")[0] in {"taskfile", "action"}:
        return "Keep task runners and automation outside clusters/."
    try:
        docs = [value for value in safe_load_all(text) if value is not None]
    except (YAMLError, ValueError, OverflowError):
        return "Invalid YAML data."
    if not docs or not all(isinstance(value, (dict, list)) for value in docs):
        return "Expected YAML mappings or sequences."
    return None


def _json_violation(path: Path, text: str) -> str | None:
    def check_block(block: dict[str, object]) -> dict[str, object]:
        data = block.get("data")
        if "provisioner" in block or (isinstance(data, dict) and "external" in data):
            raise ValueError
        return block

    tofu = path.name.endswith((".tf.json", ".tofu.json"))
    try:
        value = json.loads(text, object_hook=check_block if tofu else None)
    except ValueError:
        return "Expected valid JSON without OpenTofu provisioners or external data sources."
    if not isinstance(value, (dict, list)):
        return "Expected a JSON object or array."
    return None


def _data_violation(path: Path) -> str | None:
    text = path.read_text(encoding="utf-8-sig")
    if text.lstrip().startswith("#!") or "\0" in text:
        return "Remove the interpreter or binary content."
    if path.suffix in {".yaml", ".yml"}:
        return _yaml_violation(path, text)
    if path.suffix == ".json":
        return _json_violation(path, text)
    if path.suffix == ".sha256":
        if not text or not all(
            re.fullmatch(r"[a-fA-F0-9]{64}(?: [ *].+)?", line) for line in text.splitlines()
        ):
            return "Expected SHA-256 checksums."
    elif _HOST_HOOK.search(text):
        return "Remove OpenTofu provisioners and external data sources."
    return None


def cluster_violation(
    root: Path, name: str, mode: int, index_mode: str, *, changed: bool
) -> str | None:
    """Explain a host-side implementation without importing or executing it."""
    path = root / name
    if (
        not stat.S_ISREG(mode)
        or index_mode not in {"", "100644", "100755"}
        or any((root / parent).is_symlink() for parent in Path(name).parents if parent != Path("."))
    ):
        return "Use a regular file without links."
    if (mode & 0o111 or index_mode == "100755") and name != _REGISTERED + "run.sh":
        return "Remove executable mode in Git and the working tree."
    if name in _LEGACY:
        if changed:
            return "Frozen registered-kind path changed. Migrate the caller and remove it."
        return None
    if path.suffix not in _FORMATS:
        return "Host code and task files belong outside clusters/."
    try:
        return _data_violation(path)
    except (UnicodeError, RecursionError):
        return "Expected readable UTF-8 data without excessive nesting."
