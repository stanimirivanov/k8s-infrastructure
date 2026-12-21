"""Bind a cycle preview to the original approved attempt and staged images."""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ._inputs import Document, Inputs

if TYPE_CHECKING:
    from k8s_infrastructure_provider.image_staging import compat
    from k8s_infrastructure_provider.isolated import Target

STATUS_SECONDS = 30
POLL_MARGIN_SECONDS = 5
POLL_SECONDS = 0.1


@dataclass(frozen=True)
class Budget:
    """Reserve independent action, approval and sample time in one window."""

    duration: int
    interval: int
    action: int
    approval: int

    @property
    def required(self) -> int:
        # Allow a late opening scan and two post-restore observations so
        # the qualifier can compute native CPU deltas for restored Pods.
        return (
            2 * self.action
            + 3 * STATUS_SECONDS
            + 2 * self.approval
            + 5 * self.interval
            + POLL_MARGIN_SECONDS
        )

    def validate(self, inputs: Inputs) -> None:
        failure = inputs.runtime
        inputs.peaks.check_window(self.duration, self.interval)
        if not (10 <= self.action <= 900 and 5 <= self.approval <= 120):
            raise ValueError("Invalid action or approval deadline")
        if self.duration < self.required:
            raise failure.Failure(
                {
                    "category": "inadequate-window",
                    "phase": "window-budget",
                    "minimumDurationSeconds": self.required,
                }
            )


@dataclass(frozen=True)
class Plan:
    """Carry the only input selection permitted for this cycle."""

    inputs: Inputs
    attempt: compat.Attempt
    checkout: Path
    delegation_path: Path
    original: Document
    staged: Document
    budget: Budget
    evidence: Document


def staged_receipt(inputs: Inputs, path: Path, attempt: compat.Attempt) -> Document:
    """Verify evidence from the reviewed Argo staging producer offline."""
    preparation, image_staging, failure, digest = (
        inputs.preparation,
        inputs.images,
        inputs.runtime,
        inputs.digest,
    )
    target = attempt.target
    if path.parent != target.state_root or not re.fullmatch(
        r"image-staging-argo-[0-9a-f]{16}\.json", path.name
    ):
        raise ValueError("Select the private staged Argo receipt for this attempt")
    staged = image_staging.receipt_object(preparation.private_json(path))
    artifact = staged.get("stagingArtifactDigest", "")
    images = inputs.staging.catalog.expected_images("argo")
    binding = image_staging.stage_binding(attempt, "argo", images, artifact)
    uids = image_staging.receipt_object(staged.get("kubernetesNodeUids"))
    node_images = image_staging.receipt_object(staged.get("nodes"))
    worker = f"{target.name}-worker"
    if (
        not preparation.DIGEST.fullmatch(artifact)
        or any(staged.get(key) != value for key, value in binding.items())
        or staged.get("inventoryDigest") != digest(binding)
        or staged.get("status") != "staged"
        or staged.get("execution") != "performed"
        or staged.get("receipt") != str(path)
        or staged.get("installedAcceptance") is not False
        or "pendingPull" in staged
        or uids.keys() != attempt.owner["nodeIds"].keys()
        or any(not image_staging.UID.fullmatch(uid) for uid in uids.values())
        or len(set(uids.values())) != len(uids)
        or set(node_images) != {worker}
        or set(image_staging.receipt_object(node_images[worker])) != set(images["worker"])
    ):
        raise failure.IdentityMismatch("Argo staging receipt differs from the prepared target")
    for image, row in node_images[worker].items():
        observed = image_staging.receipt_object(row)
        if (
            observed.get("repoDigest") != inputs.staging.native.repository_digest(image)
            or not preparation.DIGEST.fullmatch(observed.get("configDigest", ""))
            or observed.get("outcome") not in {"already-cached", "pulled"}
        ):
            raise failure.IdentityMismatch("Argo staging receipt has unreviewed image evidence")
    return staged


def plan_cycle(inputs: Inputs, args: argparse.Namespace, budget: Budget) -> Plan:
    """Bind the preview to the original prepared and staged attempt."""
    if args.staging_receipt is None or any((args.request, args.host_id, args.peak_receipt)):
        raise ValueError("Cycle requires staged evidence and uses the original admission inputs")
    preparation, image_staging, failure, digest = (
        inputs.preparation,
        inputs.images,
        inputs.runtime,
        inputs.digest,
    )
    identity = inputs.staging.provider.lifecycle.profiles.identity
    target = inputs.target(
        args.consumer, args.docker_context, args.state_root, inputs.profile, args.https_port
    )
    attempt = image_staging.prepared_attempt(target.state_root)
    if attempt.target != target:
        raise failure.IdentityMismatch("Invocation differs from exact prepared selection")
    checkout = Path(attempt.admission["providerCheckout"])
    if not checkout.is_absolute() or checkout.resolve(strict=True) != checkout:
        raise failure.IdentityMismatch("Expected original canonical provider checkout")
    preparation.reviewed_checkout(checkout, attempt.selection)
    staged = staged_receipt(inputs, args.staging_receipt, attempt)
    preparation.private_json(args.delegation)
    delegation = inputs.delegation_digest(args.delegation, target)
    original = image_staging.receipt_object(
        preparation.private_json(inputs.receipt_path(target), limit=1024**2)
    )
    lifecycle_binding = {
        **identity(target),
        "schema": inputs.schema,
        "ownerNonce": attempt.owner["nonce"],
        "incarnation": attempt.owner["incarnation"],
        "sourceArtifactDigest": attempt.selection["artifactDigest"],
        "delegationDigest": delegation,
        "phase": "running",
    }
    if any(original.get(key) != value for key, value in lifecycle_binding.items()):
        raise failure.IdentityMismatch("Expected the running original Argo lifecycle receipt")
    binding = {
        "action": "cycle",
        **identity(target),
        "stateRoot": str(target.state_root),
        "providerCheckout": str(checkout),
        "providerRevision": attempt.selection["providerRevision"],
        "artifactDigest": attempt.selection["artifactDigest"],
        "coordinatorArtifactDigest": inputs.staging.provider.source_digest(),
        "attemptDirectoryId": staged["attemptDirectoryId"],
        "preparationReceiptDigest": digest(attempt.admission),
        "bootstrapReceiptDigest": digest(attempt.cold),
        "admissionRequestDigest": digest(attempt.request),
        "hostId": attempt.selection["hostId"],
        "ownerNonce": attempt.owner["nonce"],
        "incarnation": attempt.owner["incarnation"],
        "nodeIds": attempt.owner["nodeIds"],
        "kubernetesNodeUids": staged["kubernetesNodeUids"],
        "stagingReceipt": staged["receipt"],
        "stagingReceiptDigest": digest(staged),
        "delegationPath": str(args.delegation),
        "delegationDigest": delegation,
        "originalLifecycleDigest": digest(original),
        "window": {
            "durationSeconds": budget.duration,
            "intervalSeconds": budget.interval,
            "lifecycleTimeoutSeconds": budget.action,
            "approvalTimeoutSeconds": budget.approval,
            "statusTimeoutSeconds": STATUS_SECONDS,
            "minimumDurationSeconds": budget.required,
        },
    }
    return Plan(
        inputs,
        attempt,
        checkout,
        args.delegation,
        original,
        staged,
        budget,
        {**binding, "cycleDigest": digest(binding), "installedAcceptance": False},
    )


def lifecycle_record(inputs: Inputs, target: Target, original: Document) -> Document:
    """Read only the exact installation's current private evidence."""
    preparation, image_staging, failure = inputs.preparation, inputs.images, inputs.runtime
    record = image_staging.receipt_object(
        preparation.private_json(inputs.receipt_path(target), limit=1024**2)
    )
    keys = (
        "schema",
        "ownerNonce",
        "incarnation",
        "installation",
        "sourceArtifactDigest",
        "delegationDigest",
        "assetSelectionDigest",
        "controllers",
        "consumerNamespaces",
        "fenceUID",
    )
    if any(record.get(key) != original.get(key) for key in keys):
        raise failure.IdentityMismatch("Argo lifecycle installation changed")
    return record


def verify_staging_live(plan: Plan) -> None:
    """Recheck the live original engine, nodes, and contents of the Argo cache."""
    target = plan.attempt.target
    image_staging, failure = plan.inputs.images, plan.inputs.runtime
    with plan.inputs.staging.provider.network_operation(target):
        image_staging.verify_live(plan.attempt, plan.staged["kubernetesNodeUids"])
        for journal in plan.attempt.journals:
            for image, row in plan.staged["nodes"].get(journal["name"], {}).items():
                observed = plan.inputs.staging.native.inspect_staged_image(
                    target, journal, image, endpoint=plan.staged["dockerEndpoint"]
                )
                if any(row[key] != value for key, value in observed.items()):
                    raise failure.IdentityMismatch("Live Argo image differs from staged evidence")
