"""Keep admission, physical headroom and private receipts under one target lock."""

import json
import os
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .. import runtime  # noqa: TID252  Use the selected archive.
from ..cold_start import Bootstrap, HostMonitor  # noqa: TID252  Use the selected archive.
from ..cold_start import compat as cold  # noqa: TID252  Use the selected archive.
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..image_staging import NodeImages  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ._pods import Document


def reserve_receipt(
    target: isolated.DelegationTarget,
    *,
    capability: Literal["network", "database", "delegation"] = "network",
) -> Path:
    """Existing or interrupted attempts block automatic retry."""
    path = target.directory / f"{target.name}.{capability}-qualification.json"
    if target.directory.is_symlink():
        raise ValueError("Redirected capability evidence path")
    # An empty receipt also blocks retry after interrupted reservation.
    with path.open("x", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), 0o600)
    return path


def save_receipt(path: Path, evidence: Document) -> None:
    """Replace the last checkpoint without truncating earlier evidence."""
    descriptor, pending_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    pending = Path(pending_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(evidence, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(pending, path)
        runtime.records.sync_directory(path.parent)
    finally:
        pending.unlink(missing_ok=True)


@dataclass
class NetworkRun:
    """One locked continuation and its most recent verified checkpoint."""

    target: Target
    journals: list[Document]
    receipt: Document
    path: Path
    headroom: Callable[[], None]
    verified: bool = False

    def checkpoint(self, phase: str) -> None:
        """Publish only a completed phase."""
        self.receipt["lastCompletedPhase"] = phase
        save_receipt(self.path, self.receipt)

    @staticmethod
    @contextmanager
    def phase(name: str, category: str = "dependency-failure") -> Iterator[None]:
        """Classify probe failures using the selected provider's diagnostics."""
        with runtime.phase(name, category):
            yield


def _initial(provider: Bootstrap, target: Target, prior: Document) -> Document:
    return {
        **provider.lifecycle.profiles.identity(target),
        "incarnation": provider.lifecycle.runtime.incarnation(target),
        "artifactDigest": prior["artifactDigest"],
        "sourceProvenance": prior["sourceProvenance"],
        "nodeImage": prior["nodeImage"],
        "toolVersions": prior["toolVersions"],
        "networkAdmissionDigest": admission.digest(prior["networkAdmission"]),
        "startedAt": int(time.time()),
        "lastCompletedPhase": "bootstrap-verified",
        "outcome": "running",
        "installedNetworkQualified": False,
        "installedAcceptance": False,
    }


def _complete(
    provider: Bootstrap, run: NetworkRun, monitor: HostMonitor, request: Document, host_id: str
) -> None:
    monitor.finish()
    run.headroom()
    if monitor.sampler.is_alive():
        raise ValueError("Physical host memory floor was not preserved during Cilium qualification")
    receipt = run.receipt
    if (
        admission.observation.host_id() != host_id
        or provider.source_digest() != receipt["artifactDigest"]
        or provider.lifecycle.runtime.incarnation(run.target) != receipt["incarnation"]
    ):
        raise ValueError("Source, host or installed Cilium incarnation changed")
    if not run.verified or not receipt.get("networkEvidence") or not receipt.get("tlsEvidence"):
        raise ValueError("Incomplete network qualification evidence")
    receipt["toolingEvidence"] = cold.checks.tooling_metrics(request)
    provider.commands.remaining_timeout()
    receipt.update(
        outcome="qualified", lastCompletedPhase="completion", installedNetworkQualified=True
    )


@contextmanager
def _sample(
    provider: Bootstrap, target: Target, request: Document, host_id: str
) -> Iterator[NetworkRun]:
    prior, journals = provider.network_bootstrap(target, request, host_id)
    path = reserve_receipt(target)
    receipt: Document = {
        "outcome": "running",
        "installedNetworkQualified": False,
        "installedAcceptance": False,
    }
    monitor = HostMonitor()

    def headroom() -> None:
        monitor.floor.append(admission.observation.mem_available())
        if min(monitor.floor) < 4 * admission.GIB:
            raise runtime.Failure(
                {"category": "resource-admission-refused", "phase": "physical-host-floor"}
            )
        receipt["physicalDiskFreeBytes"] = NodeImages.disk_floor(
            request, host_id, prior["networkAdmission"]
        )

    try:
        receipt.update(_initial(provider, target, prior))
        save_receipt(path, receipt)
        monitor.floor.append(admission.observation.mem_available())
        monitor.sampler.start()
        run = NetworkRun(target, journals, receipt, path, headroom)
        yield run
        with runtime.phase("completion", "resource-admission-refused"):
            _complete(provider, run, monitor, request, host_id)
    except (Exception, KeyboardInterrupt) as error:
        safe = runtime.evidence(error, "network-qualification", "dependency-failure")
        receipt.update(outcome="failed", failure=safe)
        if isinstance(error, runtime.Failure):
            raise
        raise runtime.Failure(safe) from None
    finally:
        monitor.record_floor(receipt)
        save_receipt(path, receipt)


@contextmanager
def attempt(
    provider: Bootstrap, target: Target, request: Document, host_id: str
) -> Iterator[NetworkRun]:
    """Admit only the original cold target under its shared removal lock."""
    if (
        target.profile != isolated.MINIMAL_PROFILE
        or target.https_port is None
        or not target.consumer.startswith("qual-")
    ):
        raise ValueError(
            "Bounded Cilium qualification requires a minimal-demo qual- target and HTTPS listener"
        )
    with (
        isolated.deadline(900),
        provider.network_operation(target),
        _sample(provider, target, request, host_id) as run,
    ):
        yield run
