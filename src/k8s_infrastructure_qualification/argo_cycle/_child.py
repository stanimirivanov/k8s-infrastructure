"""Run an original provider entry point inside the coordinator's private copy."""

from __future__ import annotations

import argparse
import json
import sys
from importlib import import_module
from pathlib import Path
from typing import Any

type Document = dict[str, Any]


def main() -> int:
    """Retain the native lock, validation, operation and receipt writer."""
    parser = argparse.ArgumentParser()
    parser.add_argument("site_paths", nargs=2)
    parser.add_argument("module", choices=("minimal_argo", "resource_peaks", "minimal_bootstrap"))
    parser.add_argument("artifact")
    parser.add_argument("guard")
    selected, argv = parser.parse_known_args()
    sys.path.extend(selected.site_paths)
    sys.path.insert(0, str(Path.cwd()))
    if not Path("scripts/__init__.py").is_file():
        raise ValueError("Missing selected provider package")
    minimal_bootstrap = import_module("scripts.minimal_bootstrap")
    if minimal_bootstrap.source_digest() != selected.artifact:
        sys.stdout.write(json.dumps({"failure": {"category": "identity-mismatch"}}) + "\n")
        return 1
    if selected.module == "minimal_bootstrap":
        return 0
    if selected.module == "resource_peaks":
        return int(import_module("scripts.resource_peaks").main(argv))

    return _argo(json.loads(selected.guard), argv)


def _argo(guard: Document, argv: list[str]) -> int:
    minimal_argo = import_module("scripts.minimal_argo")
    observations = import_module("scripts.consumer_capacity").observations
    digest = import_module("scripts.host_admission").digest
    operate = minimal_argo.operate
    load_receipt = minimal_argo.load_receipt

    def guarded_operation(
        target: Any,
        delegation: Any,
        action: str,
        timeout: int,
        **options: Any,
    ) -> Document:
        def guarded_receipt(path: Path, expected: Document) -> Document:
            recorded: Document = load_receipt(path, expected)
            if digest(recorded) != guard["lifecycleDigest"]:
                raise ValueError("Lifecycle receipt changed after cycle approval")
            if action in ("suspend", "resume"):
                nodes = {
                    node["metadata"]["name"]: node["metadata"]["uid"]
                    for node in observations(target).values()
                }
                if nodes != guard["nodeUids"]:
                    raise ValueError("Staged Kubernetes Node identity changed")
                # Run under the lock already acquired by the original CLI.
                # Resume also checks these inputs during and after restore.
                minimal_argo.terminal_workflows(target, delegation)
                minimal_argo.reviewed_applications(target, delegation)
            return recorded

        vars(minimal_argo)["load_receipt"] = guarded_receipt
        result: Document = operate(
            target,
            delegation,
            action,
            timeout,
            **options,
        )

        return result

    if guard:
        vars(minimal_argo)["operate"] = guarded_operation
    return int(minimal_argo.main(argv))


if __name__ == "__main__":
    raise SystemExit(main())
