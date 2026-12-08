"""Run an original provider entry point inside the coordinator's private copy."""

import argparse
import json
import sys
from pathlib import Path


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
    from scripts import minimal_argo, minimal_bootstrap, resource_peaks
    from scripts.consumer_capacity import observations
    from scripts.consumer_profile import Target
    from scripts.delegated_argo_config import Delegation
    from scripts.host_admission import digest

    if minimal_bootstrap.source_digest() != selected.artifact:
        print(json.dumps({"failure": {"category": "identity-mismatch"}}))
        return 1
    if selected.module == "minimal_bootstrap":
        return 0
    if selected.module == "resource_peaks":
        return resource_peaks.main(argv)

    guard = json.loads(selected.guard)
    operate = minimal_argo.operate
    load_receipt = minimal_argo.load_receipt

    def guarded_operation(
        target: Target,
        delegation: Delegation,
        action: str,
        timeout: int,
        *,
        request: dict | None = None,
        host_id: str | None = None,
        peak_receipt: Path | None = None,
    ) -> dict:
        def guarded_receipt(path: Path, expected: dict) -> dict:
            recorded = load_receipt(path, expected)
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
                if action == "resume":
                    minimal_argo.reviewed_applications(target, delegation)
            return recorded

        vars(minimal_argo)["load_receipt"] = guarded_receipt
        return operate(
            target,
            delegation,
            action,
            timeout,
            request=request,
            host_id=host_id,
            peak_receipt=peak_receipt,
        )

    if guard:
        vars(minimal_argo)["operate"] = guarded_operation
    return minimal_argo.main(argv)
