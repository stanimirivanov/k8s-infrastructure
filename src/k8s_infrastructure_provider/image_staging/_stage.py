"""Stage reviewed provider qualification images on the original capped nodes."""

import json
import os
import re
import secrets
import subprocess  # noqa: S404  Classify bounded Docker exit codes.
import sys
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, redirect_stdout
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..cold_start import Bootstrap, Preparation  # noqa: TID252  Use the selected archive.
from ..cold_start import compat as cold  # noqa: TID252  Use the selected archive.
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ._attempt import (
    Attempt,
    Document,
    cold_available,
    prepared_attempt,
    prior_deadline,
    receipt_object,
    stage_binding,
    verify_live,
)
from ._catalog import PHASES, Catalog
from ._native import CRI_IMAGE, NodeImages

preparation = cold.preparation
host = admission.observation
digest = admission.digest
GIB = admission.GIB


@dataclass(frozen=True)
class Staging:
    """Bind the selected checkout, native commands and outer operation deadline."""

    provider: Bootstrap
    catalog: Catalog
    operation_limit: Callable[[int], AbstractContextManager[None]]

    def __post_init__(self) -> None:
        """Prevent selection of declarations from another checkout."""
        if self.catalog.root != self.provider.root:
            raise ValueError("Image catalog and provider require the same source")

    @cached_property
    def native(self) -> NodeImages:
        """Use the same runtime and source as the approved attempt."""
        return NodeImages(self.provider)

    def stage_images(
        self, attempt: Path, phase: str, inventory_path: Path, *, approved_digest: str | None
    ) -> Document:
        """Preview or execute one separately authorized qualification image phase."""
        images = self.catalog.inventory(inventory_path, phase)
        with failure.phase("attempt-binding", "identity-mismatch"):
            selected = prepared_attempt(self.provider, attempt)
            binding = stage_binding(
                self.provider, selected, phase, images, self.provider.source_digest()
            )
            result = {**binding, "inventoryDigest": digest(binding), "installedAcceptance": False}
        if approved_digest is None:
            return {**result, "status": "preview", "execution": "not-performed"}
        if (
            not preparation.DIGEST.fullmatch(approved_digest)
            or approved_digest != result["inventoryDigest"]
        ):
            raise failure.Failure({"phase": "phase-inventory", "category": "inventory-changed"})
        return self._execute(selected, result)

    def _verify_node_image_store(
        self, attempt: Attempt, journal: Document, roots: list[Path]
    ) -> int:
        """Resolve the kind node's writable /var volume on the Docker host."""
        mounts = json.loads(
            self.native.docker_at_endpoint(
                attempt.selection["dockerEndpoint"],
                ["inspect", "--type", "container", "--format", "{{json .Mounts}}", journal["id"]],
            )
        )
        if not isinstance(mounts, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("Destination"), str)
            for row in mounts
        ):
            raise ValueError("Malformed node volume inventory")
        containerd = Path("/var/lib/containerd")
        candidates = [
            row
            for row in mounts
            if containerd.is_relative_to(Path(row["Destination"]))
            or Path(row["Destination"]).is_relative_to(containerd)
        ]
        if len(candidates) != 1:
            raise ValueError("Expected one native kind /var mount for containerd")
        mount = candidates[0]
        name, source = mount.get("Name"), mount.get("Source")
        if (
            mount["Destination"] != "/var"
            or mount.get("Type") != "volume"
            or mount.get("Driver") != "local"
            or mount.get("RW") is not True
            or not isinstance(name, str)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name)
            or not isinstance(source, str)
            or not any(Path(source) == root / "volumes" / name / "_data" for root in roots)
        ):
            raise ValueError("Expected the Docker-owned local kind volume")
        path = host.ordinary_path(source)
        host.physical_filesystem(path)
        return path.stat().st_dev

    def _verify_staging_budget(self, attempt: Attempt, result: Document) -> None:
        """Check the reviewed physical stores, aggregate disk guard and tooling scope."""
        target, selection, request = attempt.target, attempt.selection, attempt.request
        boot = selection["hostId"]
        preparation.verify_scope(selection, host.memory_observation(request))
        stores = self.provider.physical_engine(target, selection["dockerEndpoint"])
        cold.checks.verify_stores(request, None, stores)
        paths = {item["id"]: host.ordinary_path(item["path"]) for item in request["disk"]}
        if (
            preparation.store_ids(boot, stores) != attempt.admission.get("dockerStoreIds")
            or {key: preparation.physical_id(boot, path) for key, path in paths.items()}
            != selection["diskPhysicalIds"]
        ):
            raise failure.IdentityMismatch("Reviewed disk identity changed")
        allowance: dict[int, int] = {}
        for item in request["disk"]:
            if item["category"] == "images" and item["limitBytes"] > 0:
                device = paths[item["id"]].stat().st_dev
                allowance[device] = allowance.get(device, 0) + item["limitBytes"]
        with failure.phase("image-store", "unsupported-storage"):
            image_devices = {
                self._verify_node_image_store(attempt, journal, stores["retained"])
                for journal in attempt.journals
            }
            if not image_devices <= allowance.keys():
                raise ValueError("Kind node image store has no approved image filesystem account")
        decision = attempt.cold["admission"]
        available = self.native.disk_floor(request, boot, decision)
        baseline = cold_available(decision)
        budgets = {}
        for device in image_devices:
            filesystem = digest([boot, device])
            budgets[filesystem] = {
                "coldAvailableBytes": baseline[filesystem],
                "currentAvailableBytes": available[filesystem],
                "imageAllowanceBytes": allowance[device],
                "freeSpaceReductionBytes": max(0, baseline[filesystem] - available[filesystem]),
            }
        result["imageFilesystemBudget"] = budgets
        if any(
            row["freeSpaceReductionBytes"] > row["imageAllowanceBytes"] for row in budgets.values()
        ):
            raise ValueError("Shared filesystem reduction exceeds the reviewed image allowance")
        if host.mem_available() < 4 * GIB:
            raise ValueError("Host memory fell below the reviewed floor")

    def _execute(self, attempt: Attempt, result: Document) -> Document:
        """Serialize stage execution and preserve an independent receipt per invocation."""
        target = attempt.target
        with failure.phase("phase-receipt", "private-evidence-unavailable"):
            directory = attempt.directory_info
            preparation.verify_directory(target.state_root, directory)
            descriptor = os.open(target.state_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if not os.path.samestat(directory, os.fstat(descriptor)):
                    raise failure.IdentityMismatch("Prepared attempt directory changed")
                name = f"image-staging-{result['phase']}-{secrets.token_hex(8)}.json"
                path = Path(f"/proc/self/fd/{descriptor}") / name
                result.update(
                    status="in-progress",
                    execution="performed",
                    receipt=str(target.state_root / name),
                    startedAt=int(time.time()),
                    nodes={},
                )
                cold.docker.write_receipt(path, result)
                self._run_stage(attempt, result, path)
            finally:
                os.close(descriptor)
        return result

    def _run_stage(self, attempt: Attempt, result: Document, path: Path) -> None:
        try:
            # Docker progress goes to stderr so stdout remains a single result.
            with (
                redirect_stdout(sys.stderr),
                self.operation_limit(900),
                failure.phase("target-lock", "operation-in-progress"),
                self.provider.network_operation(attempt.target),
            ):
                with failure.phase("live-identity", "identity-mismatch"):
                    preparation.verify_directory(attempt.target.state_root, attempt.directory_info)
                    result["kubernetesNodeUids"] = verify_live(self.provider, attempt)
                with failure.phase("staging-budget", "resource-floor"):
                    self._verify_staging_budget(attempt, result)
                with failure.phase("prior-phase-receipts", "private-evidence-unavailable"):
                    retry_after = self._earlier_pull_deadline(attempt, result, path)
                self._stage_inventory(attempt, result, path, retry_after=retry_after)
            result["status"] = "staged"
        except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001  Persist sanitized partial evidence.
            result.update(status="incomplete", failure=failure.evidence(error, "image-staging"))
        result["finishedAt"] = int(time.time())
        cold.docker.write_receipt(path, result)

    def _earlier_pull_deadline(self, attempt: Attempt, result: Document, path: Path) -> int:
        """Retain prior evidence and detect an in-node pull that may still run."""
        latest = 0
        phase_pattern = "|".join(PHASES)
        for prior in attempt.target.state_root.iterdir():
            if prior.name == path.name or not re.fullmatch(
                rf"image-staging-({phase_pattern})-[0-9a-f]{{16}}\.json", prior.name
            ):
                continue
            self.provider.commands.remaining_timeout()
            previous = receipt_object(preparation.private_json(prior))
            latest = max(latest, prior_deadline(previous, result))
        return latest

    def _stage_inventory(
        self,
        attempt: Attempt,
        result: Document,
        path: Path,
        *,
        retry_after: int,
    ) -> None:
        target, selection = attempt.target, attempt.selection
        endpoint = selection["dockerEndpoint"]
        for journal in attempt.journals:
            role, node = journal["role"], journal["name"]
            for image in result["images"][role]:
                with failure.phase("image-cache", "invalid-runtime-inventory"):
                    cached = self.native.in_cache(attempt, journal, image)
                if not cached:
                    self._before_pull(attempt, result, retry_after)
                    with failure.phase("image-pull", "dependency-failure"):
                        self._pull_image(attempt, journal, image, result, path)
                with failure.phase("image-readback", "unreviewed-image-digest"):
                    observed = self.native.inspect_staged_image(
                        target, journal, image, endpoint=endpoint
                    )
                    observed["outcome"] = "already-cached" if cached else "pulled"
                result["nodes"].setdefault(node, {})[image] = observed
                result.pop("pendingPull", None)
                cold.docker.write_receipt(path, result)
                if not cached:
                    with failure.phase("staging-budget", "resource-floor"):
                        self._verify_staging_budget(attempt, result)
        self._recheck_nodes(attempt, result)
        with failure.phase("staging-budget", "resource-floor"):
            self._verify_staging_budget(attempt, result)

    def _before_pull(self, attempt: Attempt, result: Document, retry_after: int) -> None:
        if time.monotonic() < retry_after:
            raise failure.Failure({"phase": "image-pull", "category": "earlier-pull-pending"})
        with failure.phase("staging-budget", "resource-floor"):
            self._verify_staging_budget(attempt, result)
        self._recheck_nodes(attempt, result)

    def _recheck_nodes(self, attempt: Attempt, result: Document) -> None:
        with failure.phase("live-identity", "identity-mismatch"):
            preparation.verify_directory(attempt.target.state_root, attempt.directory_info)
            verify_live(self.provider, attempt, result["kubernetesNodeUids"])

    def _pull_image(
        self, attempt: Attempt, journal: Document, image: str, result: Document, path: Path
    ) -> None:
        target, selection = attempt.target, attempt.selection
        with isolated.deadline(15):
            Preparation(self.provider).verify_daemon(target, selection)
        seconds = min(120, self.provider.commands.remaining_timeout() - 12)
        if seconds <= 0:
            raise TimeoutError("Insufficient time for bounded image staging")
        # Allow for a late in-node launch before the client deadline plus
        # the in-node timeout and kill grace. The receipt precedes execution.
        retry_delay = 2 * seconds + 20
        recorded_at = time.monotonic()
        result["pendingPull"] = {
            "node": journal["name"],
            "id": journal["id"],
            "image": image,
            "retryAfter": int(time.time()) + retry_delay,
            "retryAfterMonotonic": int(recorded_at) + retry_delay,
        }
        cold.docker.write_receipt(path, result)
        if time.monotonic() - recorded_at > 4:
            raise TimeoutError("Insufficient retry horizon after persisting pull intent")
        # Pin the physical endpoint after verifying the named Docker context.
        # An in-node timeout still applies if the outer Docker client exits.
        with isolated.deadline(seconds + 10):
            try:
                self.native.image_command(
                    target,
                    journal["id"],
                    [
                        "timeout",
                        "--signal=TERM",
                        "--kill-after=5s",
                        f"{seconds}s",
                        *CRI_IMAGE,
                        "pull",
                        image,
                    ],
                    endpoint=selection["dockerEndpoint"],
                )
            except subprocess.CalledProcessError as error:
                if error.returncode in {124, 137}:
                    raise TimeoutError("In-node staging deadline exhausted") from None
                raise
