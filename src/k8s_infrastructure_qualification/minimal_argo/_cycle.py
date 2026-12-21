"""Publish qualification only after a second stable observation of restored Pods."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ._evidence import Document, Evidence, Measurement, Target


@dataclass(frozen=True)
class Qualification[T: Target, D]:
    """Bind the independent evidence reader to an observed lifecycle."""

    evidence: Evidence
    inventory: Callable[[T, D, Document], dict[str, Document]]
    controller_pods: Callable[[T, D, dict[str, Document]], dict[str, list[Document]]]
    observation: Callable[[T, dict[str, Document], dict[str, list[Document]]], Document]
    restored_initializers: Callable[[T, dict[str, list[Document]], Document], list[Document]]
    summary: Callable[[T, Document, Document], Document]
    private: Callable[[Path], None]
    check_failure_events: Callable[[T], None]
    read_bounded: Callable[[Path, int], str]
    save_receipt: Callable[[Path, Document], None]
    digest: Callable[[object], str]
    bind: Callable[[T, Document, str], Measurement]

    def qualify(  # noqa: PLR0913  Preserve the checkout qualification callback.
        self,
        target: T,
        delegation: D,
        receipt: Document,
        request: Document,
        host_id: str,
        path: Path,
    ) -> Document:
        """Validate one disposable cycle and publish only stable evidence.

        Raise ValueError on identity drift or conflicting output. Return
        an incomplete verdict when native peak coverage is insufficient.
        """
        if not target.consumer.startswith("qual-") or receipt["phase"] != "running":
            raise ValueError("Argo qualification requires a running disposable qual- target")
        current = self.inventory(target, delegation, receipt)
        pods = self.controller_pods(target, delegation, current)
        current_pods = self.observation(target, current, pods)
        history = receipt["history"]
        self._check_cycle(target, history, pods, current_pods)
        validated_path = self._peak_path(target, path)
        measurement = self.bind(target, request, host_id)
        window, samples, peak, checksum = self.evidence.peak_records(
            target, validated_path, measurement.provenance
        )
        evidence = self.evidence.assess(
            target, history, current, window, samples, peak, measurement.initial_tooling
        )
        self.check_failure_events(target)
        final = self.inventory(target, delegation, receipt)
        final_pods = self.controller_pods(target, delegation, final)
        if current_pods != self.observation(target, final, final_pods) or history[
            "restoredInitializers"
        ] != self.restored_initializers(target, final_pods, history["restoredPods"]):
            raise ValueError("Argo controller Pods changed while qualifying the observed cycle")
        phase = "incomplete" if evidence["reasons"] else "qualified"
        output = (
            target.directory / f"{target.name}.argo-qualification.{window['collectionId']}.json"
        )
        record = {
            "schema": "minimal-argo-qualification.v1",
            "sourceArtifactDigest": receipt["sourceArtifactDigest"],
            "assetSelectionDigest": receipt["assetSelectionDigest"],
            "delegationDigest": receipt["delegationDigest"],
            "ownerNonce": receipt["ownerNonce"],
            "installation": receipt["installation"],
            "lifecycleReceiptDigest": self.digest(receipt),
            "peakReceiptDigest": checksum,
            "windowIdentity": measurement.provenance,
            "lifecycle": history,
            **self.summary(target, {**receipt, "phase": phase}, current_pods),
            **evidence,
        }
        if os.path.lexists(output):
            self.private(output)
            if json.loads(self.read_bounded(output, 1024**2)) != record:
                raise ValueError(
                    "Qualification receipt exists for this window and differs; retain it"
                )
        else:
            self.save_receipt(output, record)
        return {
            "phase": phase,
            "target": target.name,
            "incarnation": receipt["incarnation"],
            "qualificationEvidence": output.name,
            "reasons": evidence["reasons"],
            "initializerNativePeakCoverage": evidence["initializerNativePeakCoverage"],
            "installedAcceptance": False,
        }

    def _check_cycle(
        self, target: T, history: Document, pods: dict[str, list[Document]], current_pods: Document
    ) -> None:
        if (
            not {
                "suspendStartedAtUnixNs",
                "suspendCompletedAtUnixNs",
                "resumeStartedAtUnixNs",
                "resumeCompletedAtUnixNs",
                "previousPods",
                "restoredPods",
                "restoredInitializers",
            }
            <= history.keys()
            or any(not state["observed"] for state in current_pods.values())
            or history["restoredPods"]
            != {name: entry["pods"] for name, entry in current_pods.items()}
        ):
            raise ValueError("Require an observed suspend/resume cycle with the same restored Pods")
        if history["restoredInitializers"] != self.restored_initializers(
            target, pods, history["restoredPods"]
        ):
            raise ValueError("Installed Argo initializer evidence differs from the observed cycle")

    def _peak_path(self, target: T, path: Path) -> Path:
        validated_path = Path(os.path.abspath(path))
        if validated_path.parent != target.directory or validated_path.suffix != ".jsonl":
            raise ValueError("Use an existing private peak receipt in the exact target directory")
        self.private(validated_path)
        if validated_path.stat().st_size > self.evidence.peaks.MAX_RECEIPT_BYTES:
            raise ValueError("Peak evidence exceeds its declared byte bound")
        return validated_path
