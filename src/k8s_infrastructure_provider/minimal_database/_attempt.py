"""Keep controller qualification inside the admitted network lifetime."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..cold_start import HostMonitor  # noqa: TID252  Use the selected archive.
from ..cold_start import compat as cold  # noqa: TID252  Use the selected archive.
from ..database import Database  # noqa: TID252  Use the selected archive.
from ..host_admission import compat as admission  # noqa: TID252  Use the selected archive.
from ..image_staging import NodeImages  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ..minimal_network import MinimalNetwork  # noqa: TID252  Use the selected archive.
from ..minimal_network import compat as net  # noqa: TID252  Use the selected archive.
from ._controllers import Controllers
from ._resources import Budget
from ._rollout import Rollout

type Document = dict[str, Any]


class _Probes(Protocol):
    def certificate_admission(self, target: Target, issuer: Document) -> Document: ...
    def issuer_evidence(self, target: Target, issuer: Document) -> Document: ...
    def certificate_evidence(self, target: Target, certificates: list[Document]) -> Document: ...
    def cnpg_admission(self, target: Target, *, postgres_image: str | None = None) -> Document: ...
    def barman_service_evidence(
        self, target: Target, expected: Document, pod_uid: str, worker: str
    ) -> Document: ...
    def recovery_certificate(self, server_certificate: Document) -> Document: ...
    def create_recovery_certificate(self, target: Target, certificate: Document) -> None: ...
    def probe_ca_injection(self, target: Target) -> Document: ...


class _Workloads(Protocol):
    def __call__(self, target: Target, *, images: Document) -> list[Document]: ...


@dataclass
class MinimalDatabase:
    """Bind the network continuation to its database provider and proof adapters."""

    database: Database
    network: MinimalNetwork
    controllers: Controllers
    budget: Budget
    probes: _Probes
    workloads: _Workloads

    def __post_init__(self) -> None:
        if (
            self.database.lifecycle is not self.network.bootstrap.lifecycle
            or self.database.assets.root != self.network.bootstrap.root
        ):
            raise ValueError("Database and network require the same provider source")

    def qualify(self, target: Target, request: Document, expected_host_id: str) -> Document:
        """Continue a successful, unchanged network qualification."""
        if (
            target.profile != isolated.MINIMAL_PROFILE
            or target.https_port is None
            or not target.consumer.startswith("qual-")
        ):
            raise ValueError(
                "Database qualification requires a minimal-demo qual- target and HTTPS listener"
            )
        bootstrap = self.network.bootstrap
        with isolated.deadline(1200), bootstrap.network_operation(target):
            with failure.phase("network-continuation", "identity-mismatch"):
                cold_start, journals, previous, incarnation = self._prior(
                    target, request, expected_host_id
                )
                path = net.reserve_receipt(target, capability="database")
            receipt = self._initial(target, cold_start, previous, incarnation)
            net.save_receipt(path, receipt)
            monitor = HostMonitor()
            headroom = self._headroom(monitor, receipt, request, expected_host_id)
            rollout = Rollout(target, journals, receipt, path, previous, headroom, provider=self)
            return self._run(rollout, monitor, request, expected_host_id)

    @staticmethod
    def _headroom(
        monitor: HostMonitor, receipt: Document, request: Document, expected_host_id: str
    ) -> Callable[[], None]:
        def headroom() -> None:
            with failure.phase("physical-host-memory", "resource-admission-refused"):
                monitor.sample_once()
                if min(monitor.floor) < 4 * admission.GIB:
                    raise ValueError("Physical host memory fell below the reviewed floor")
            with failure.phase("physical-host-disk", "resource-admission-refused"):
                receipt["physicalDiskFreeBytes"] = NodeImages.disk_floor(
                    request, expected_host_id, receipt["hostAdmission"]
                )

        return headroom

    def _run(
        self, rollout: Rollout, monitor: HostMonitor, request: Document, expected_host_id: str
    ) -> Document:
        bootstrap = self.network.bootstrap
        receipt = rollout.receipt
        try:
            monitor.sample_once()
            monitor.sampler.start()
            rollout.run()
            with failure.phase("completion", "resource-admission-refused"):
                monitor.finish()
                rollout.headroom()
                if (
                    monitor.sampler.is_alive()
                    or admission.observation.host_id() != expected_host_id
                    or bootstrap.source_digest() != receipt["artifactDigest"]
                    or bootstrap.lifecycle.runtime.incarnation(rollout.target)
                    != receipt["incarnation"]
                ):
                    raise ValueError("Source, host or database target incarnation changed")
                receipt["toolingEvidence"] = cold.checks.tooling_metrics(request)
                bootstrap.commands.remaining_timeout()
            receipt.update(
                outcome="qualified",
                lastCompletedPhase="completion",
                installedDatabaseControllersQualified=True,
            )
            return receipt
        except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001  Keep unexpected failures private.
            safe = failure.evidence(error, "database-qualification", "dependency-failure")
            receipt.update(outcome="failed", failure=safe)
            raise failure.Failure(safe) from None
        finally:
            monitor.record_floor(receipt)
            net.save_receipt(rollout.path, receipt)

    def _prior(
        self, target: Target, request: Document, expected_host_id: str
    ) -> tuple[Document, list[Document], Document, str]:
        bootstrap = self.network.bootstrap
        # Recheck original receipts, stores, cgroups and request.
        # This stage reserves no further images or retained data.
        cold, journals = bootstrap.network_bootstrap(target, request, expected_host_id)
        previous = json.loads(
            isolated.read_bounded(
                target.directory / f"{target.name}.network-qualification.json",
                1024**2,
            )
        )
        incarnation = bootstrap.lifecycle.runtime.incarnation(target)
        if (
            any(
                previous.get(key) != value
                for key, value in bootstrap.lifecycle.profiles.identity(target).items()
            )
            or previous.get("incarnation") != incarnation
            or previous.get("artifactDigest") != cold["artifactDigest"]
            or previous.get("sourceProvenance") != cold["sourceProvenance"]
            or previous.get("nodeImage") != cold["nodeImage"]
            or previous.get("toolVersions") != cold["toolVersions"]
            or previous.get("outcome") != "qualified"
            or previous.get("lastCompletedPhase") != "completion"
            or previous.get("installedNetworkQualified") is not True
            or not previous.get("fixturePods")
            or not previous.get("controllerPods")
        ):
            raise ValueError(
                "Exact successful network qualification with its retained fixtures required"
            )
        return cold, journals, previous, incarnation

    def _initial(
        self, target: Target, cold: Document, previous: Document, incarnation: str
    ) -> Document:
        bootstrap = self.network.bootstrap
        return {
            **bootstrap.lifecycle.profiles.identity(target),
            "incarnation": incarnation,
            "artifactDigest": cold["artifactDigest"],
            "sourceProvenance": cold["sourceProvenance"],
            "nodeImage": cold["nodeImage"],
            "toolVersions": cold["toolVersions"],
            "networkReceiptDigest": admission.digest(previous),
            "networkSelection": previous["networkSelection"],
            "networkFixturePodUIDs": {
                name: pod["uid"] for name, pod in previous["fixturePods"].items()
            },
            "hostAdmission": cold["networkAdmission"],
            "kernelEvidenceByStage": {
                "pre-cilium": previous["kernelEvidenceByStage"]["pre-cilium"],
                "qualified-network": previous["kernelEvidenceByStage"]["fixture-traffic"],
            },
            "nodePeakCeilingBytes": dict(previous["nodePeakCeilingBytes"]),
            "startedAt": int(time.time()),
            "lastCompletedPhase": "network-verified",
            "outcome": "running",
            "installedDatabaseControllersQualified": False,
            "installedAcceptance": False,
        }
