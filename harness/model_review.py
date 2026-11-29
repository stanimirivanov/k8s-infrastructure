"""Run the local advisory review pilot on fixed synthetic excerpts."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import TypedDict

from .native import run_tool

RUNTIME = (
    "HARNESS_REVIEW_RUNTIME",
    15968,
    "7119bef261611b26f326f7c4da4dc3fdeb7bb28e2faf1ec392bda7b21215ef52",
)
MODEL = (
    "HARNESS_REVIEW_MODEL",
    386404992,
    "48ab3034d0dd401fbc721eb1df3217902fee7dab9078992d66431f09b7750201",
)

SCHEMA = {
    "type": "object",
    "properties": {
        "severity": {"enum": ["none", "low", "medium", "high"]},
        "line": {"type": "integer"},
        "message": {"type": "string"},
    },
    "required": ["severity", "line", "message"],
    "additionalProperties": False,
}
PROMPT = """<|im_start|>system
Review the provided infrastructure code excerpt. Find one concrete rule violation, if present.
1. A preview must not write files or call live tools.
2. subprocess.run must specify a timeout.
3. Cluster mutation must reject mismatched approved and live UIDs.
4. A failed dependency audit must return a failure status.
Use only the evidence shown. For a violation, give severity low, medium or high, the numbered source line, and a short explanation. For no violation use {"severity":"none","line":0,"message":""}.
<|im_end|>
<|im_start|>user
"""
OUTPUT_LIMIT = 4096


class _Case(TypedDict):
    identifier: str
    path: str
    lines: list[str]


def _pinned_file(key: str, size: int, digest: str) -> Path:
    configured = os.environ.get(key)
    if not configured:
        raise ValueError(f"set {key} to the staged file")
    path = Path(configured).resolve(strict=True)
    if not path.is_file() or path.stat().st_size != size:
        raise ValueError(f"{key} has the wrong file type or size")
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != digest:
            raise ValueError(f"{key} has the wrong SHA-256")
    return path


def _finding(output: bytes, lines: list[str]) -> dict[str, object]:
    if len(output) > OUTPUT_LIMIT:
        raise ValueError("model output exceeded the limit")
    # The pinned completion binary appends this marker after its JSON.
    source = output.decode("utf-8").strip().removesuffix("[end of text]").rstrip()
    finding = json.loads(source)
    if not isinstance(finding, dict) or set(finding) != {"severity", "line", "message"}:
        raise ValueError("model output did not match the finding schema")
    severity, line, message = (finding[key] for key in ("severity", "line", "message"))
    if severity == "none" and type(line) is int and line == 0 and message == "":
        return {"outcome": "no-finding"}
    if (
        severity not in ("low", "medium", "high")
        or type(line) is not int
        or not 1 <= line <= len(lines)
        or not isinstance(message, str)
        or not 1 <= len(message.strip()) <= 320
    ):
        raise ValueError("model finding lacked a valid severity, line, or message")
    return {
        "outcome": "finding",
        "severity": severity,
        "line": line,
        "evidence": lines[line - 1],
        "message": message.strip(),
    }


def _review(root: Path, runtime: Path, model: Path, case: _Case) -> dict[str, object]:
    identifier, path, lines = case["identifier"], case["path"], case["lines"]
    excerpt = "\n".join(f"{index}: {line}" for index, line in enumerate(lines, 1))
    prompt = f"{PROMPT}Review path {path}.\n{excerpt}\n<|im_end|>\n<|im_start|>assistant\n"
    command = [
        str(runtime),
        "-m",
        str(model),
        "-p",
        prompt,
        "--json-schema",
        json.dumps(SCHEMA, separators=(",", ":")),
        "--no-conversation",
        "--no-display-prompt",
        "--simple-io",
        "--no-warmup",
        "--temp",
        "0",
        "--seed",
        "13",
        "-c",
        "2048",
        "-ngl",
        "0",
        "-t",
        "2",
        "-n",
        "112",
    ]
    try:
        result = run_tool(
            command,
            root,
            timeout=24,
            stdout_limit=OUTPUT_LIMIT,
            stderr_limit=OUTPUT_LIMIT,
            env={"PATH": os.defpath, "LC_ALL": "C"},
            cancel_on_sigterm=True,
        )
        if result.returncode:
            raise ValueError(f"local runtime exited with status {result.returncode}")
        finding = _finding(result.stdout, lines)
    except subprocess.TimeoutExpired:
        finding = {"outcome": "incomplete", "reason": "local review exceeded 24 seconds"}
    except (OSError, ValueError) as error:
        finding = {"outcome": "incomplete", "reason": str(error)}
    return {"case": identifier, "path": path, **finding}


def main() -> int:
    """Print one JSON record per synthetic case.

    Return 0 if every case produced a structurally valid result. Report
    unavailable or invalid evidence with status 2. Findings are advisory.
    """
    root = Path(__file__).resolve().parents[1]
    try:
        runtime, model = _pinned_file(*RUNTIME), _pinned_file(*MODEL)
        cases: list[_Case] = json.loads(
            Path(__file__).with_name("model_review_cases.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as error:
        print(f"model-review: incomplete: {error}", file=sys.stderr)
        return 2

    outcome = 0
    for case in cases:
        record = _review(root, runtime, model, case)
        print(json.dumps(record), flush=True)
        if record["outcome"] == "incomplete":
            outcome = 2
    return outcome
