"""Coordinate bounded controller installation with injected evidence producers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import reference  # noqa: TID252  Use the selected archive.
from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..assets import compat as assets_api  # noqa: TID252  Use the selected archive.
from ..database import compat as db_api  # noqa: TID252  Use the selected archive.
from ..minimal_network import compat as net  # noqa: TID252  Use the selected archive.
from ..network import compat as cni_api  # noqa: TID252  Use the selected archive.
from ..network import resources as pod_resources  # noqa: TID252  Use the selected archive.
from . import _resources as resources
from ._controllers import deployment_evidence

if TYPE_CHECKING:
    from ._attempt import MinimalDatabase

from ..isolated import Target  # noqa: TID252  Use the selected archive.

type Document = dict[str, Any]


@dataclass
class Plan:
    """Keep the rendered custom objects together through recovery."""

    groups: Document
    release: Document
    storage: Document
    issuer: Document
    certificates: list[Document]
    service: Document


def _plan(groups: Document, release: Document, storage: Document) -> Plan:
    custom = {
        (group, *reference(item)): item
        for group, items in groups.items()
        for item in items
        if item["kind"] not in db_api.BUILTINS
    }
    if set(custom) != {
        ("barman", "Issuer", "selfsigned-issuer", "cnpg-system"),
        ("barman", "Certificate", "barman-cloud-client", "cnpg-system"),
        ("barman", "Certificate", "barman-cloud-server", "cnpg-system"),
    }:
        raise ValueError("Unexpected database custom resource inventory")
    issuer = custom["barman", "Issuer", "selfsigned-issuer", "cnpg-system"]
    server = custom["barman", "Certificate", "barman-cloud-server", "cnpg-system"]
    certificates = [
        custom["barman", "Certificate", "barman-cloud-client", "cnpg-system"],
        server,
    ]
    barman_service = next(
        item
        for item in groups["barman"]
        if reference(item) == ("Service", "barman-cloud", "cnpg-system")
    )
    return Plan(groups, release, storage, issuer, certificates, barman_service)


@dataclass
class Rollout:
    """Track admitted identities and publish durable controller checkpoints."""

    target: Target
    journals: list[Document]
    receipt: Document
    path: Path
    previous: Document
    headroom: Callable[[], None]
    provider: MinimalDatabase = field(kw_only=True)
    active: dict[str, tuple[str, Document]] = field(default_factory=dict, init=False)
    cilium: Document = field(default_factory=dict, init=False)
    fixtures: list[Document] = field(default_factory=list, init=False)
    bounds: Document = field(default_factory=dict, init=False)
    manifests: Document = field(default_factory=dict, init=False)
    staged: Document = field(default_factory=dict, init=False)

    def publish(self, phase: str, *, drained: str | None = None) -> None:
        self.receipt["lastCompletedPhase"] = phase
        self.receipt["controllerPods"] = {
            name: {"deploymentUID": uid, **pod}
            for name, (uid, pod) in self.active.items()
            if name != drained
        }
        net.save_receipt(self.path, self.receipt)

    def inspect(self, names: set[str]) -> dict[str, tuple[str, Document]]:
        expected = [self.manifests[name] for name in sorted(names)]
        found = self.provider.database.inventory(self.target, expected)
        replicas = self.provider.network.list_resources(self.target, "replicasets")
        pods = self.provider.network.list_resources(self.target, "pods")
        return {
            item["metadata"]["name"]: deployment_evidence(
                self.target, item, found.get(reference(item)), (replicas, pods), self.staged
            )
            for item in expected
        }

    def checkpoint(self, *, drained: str | None = None) -> None:
        self.headroom()
        previous = self.previous
        target = self.target
        fixture_uids = {pod["uid"] for pod in previous["fixturePods"].values()}
        foundation = self.provider.network.foundation(
            target,
            set(self.cilium),
            fixture_uids,
            previous["networkSelection"],
            additional={
                reference(self.manifests[name]): item[0] for name, item in self.active.items()
            },
        )
        net.check_foundation_bounds(
            foundation["systemRequestsByRole"], foundation["systemLimitsByRole"]
        )
        if (
            foundation != previous["foundation"]
            or self.provider.network.controller_pods(
                target, self.cilium, previous["resourceEnvelope"]["pods"], previous["cachedImages"]
            )
            != previous["controllerPods"]
            or self.provider.network.fixture_pods(target, self.fixtures, previous["cachedImages"])
            != previous["fixturePods"]
            or self.provider.database.lifecycle.runtime.read_readiness(target)
            != previous["nodeAllocatable"]
            or self.inspect({name for name in self.active if name != drained})
            != {name: item for name, item in self.active.items() if name != drained}
        ):
            raise ValueError(
                "Database continuation found a changed foundation, network fixture or controller"
            )
        self.provider.network.check_failure_events(target)
        self.receipt["nodeAllocatable"] = previous["nodeAllocatable"]

    def peak(self, phase: str, budget: Document) -> None:
        self.provider.network.record_peaks(self.target, self.journals, self.receipt, phase, budget)

    def start(self, name: str) -> None:
        with failure.phase(f"startup-{name}", "dependency-failure"):
            manifest = self.manifests[name]
            self.checkpoint()
            self.receipt.setdefault("admittedPodBoundsByStage", {})[f"startup-{name}"] = (
                self.provider.controllers.admit_pod(self.target, manifest)
            )
            self.provider.controllers.create_objects(self.target, [manifest])
            self.provider.controllers.wait_deployment(self.target, manifest)
            self.active[name] = self.inspect({name})[name]
            self.checkpoint()
            self.peak(f"startup-{name}", self.bounds["startupByController"][name])
            self.publish(f"startup-{name}")

    def restart(self, name: str) -> None:
        with failure.phase(f"restart-{name}", "dependency-failure"):
            manifest = self.manifests[name]
            self.checkpoint()
            uid, prior = self.active[name]
            self.receipt.setdefault("admittedPodBoundsByStage", {})[f"restart-{name}"] = (
                self.provider.controllers.admit_pod(self.target, manifest)
            )

            def drained() -> None:
                self.checkpoint(drained=name)
                self.receipt.setdefault("replacements", {})[name] = {
                    "deploymentUID": uid,
                    "oldPodUID": prior["uid"],
                    "oldPodTerminated": True,
                }
                self.publish(f"drained-{name}", drained=name)

            self.provider.controllers.restart_controller(
                self.target, manifest, uid, prior["uid"], drained
            )
            self.provider.controllers.wait_deployment(self.target, manifest)
            replacement_uid, replacement = self.inspect({name})[name]
            if replacement_uid != uid or replacement["uid"] == prior["uid"]:
                raise ValueError("Database controller did not replace only its Pod")
            self.active[name] = replacement_uid, replacement
            self.checkpoint()
            self.peak(f"restart-{name}", self.bounds["oneReplacementByController"][name])
            self.receipt["replacements"][name]["newPodUID"] = replacement["uid"]
            self.publish(f"restart-{name}")

    def _assets(self) -> tuple[Document, Document]:
        target, prior, receipt = self.target, self.previous, self.receipt
        db = self.provider.database.assets
        cni = self.provider.network.network.assets
        database_bytes = db.release_bytes()
        network_bytes = assets_api.read_release_declaration(cni.release_file())
        if (
            self.provider.network.bootstrap.source_digest(
                database_release=database_bytes,
                network_release=network_bytes,
            )
            != receipt["artifactDigest"]
        ):
            raise ValueError("Release selections or source changed after cold admission")
        release = db.selection(database_bytes)
        network_release = cni.selection(network_bytes)
        if (
            network_release != prior["artifactPins"]
            or cni.labels(target, release=network_release)[cni_api.SELECTION_LABEL]
            != prior["networkSelection"]
        ):
            raise ValueError("Network qualification artifact selection changed")
        assets = db.download_bounded(
            database_bytes, timeout=self.provider.network.bootstrap.commands.remaining_timeout(180)
        )
        chart, apis = cni.download_bounded(
            network_bytes, timeout=self.provider.network.bootstrap.commands.remaining_timeout(180)
        )
        _, documents, network_bounds = cni.render_accounted(
            target,
            chart,
            apis,
            release=network_release,
            timeout=self.provider.network.bootstrap.commands.remaining_timeout(60),
        )
        self.cilium = pod_resources.controllers(documents)
        self.fixtures = self.provider.workloads(target, images=network_release["probes"])
        if network_bounds != prior["resourceEnvelope"]:
            raise ValueError("Network qualification resource selection changed")
        return release, assets

    def _admit(self, groups: Document, assets: Document, storage: Document) -> list[Document]:
        target, prior, receipt = self.target, self.previous, self.receipt
        with failure.phase("controller-admission", "resource-admission-refused"):
            images = resources.required_images(groups)
            self.staged = self.provider.network.staged_images(target, self.journals, images)
            self.checkpoint()
            builtins = [
                item
                for group in groups.values()
                for item in group
                if item["kind"] in db_api.BUILTINS
            ] + [storage]
            if self.provider.database.inventory(target, builtins):
                raise ValueError("Existing database resources prevent a disposable qualification")
            receipt["storageDriver"] = self.provider.database.verify_driver(
                target, assets["kind-storage"]
            )
            self.peak(
                "database-admission",
                self.provider.budget.stage_fit(
                    target,
                    prior["resourceEnvelope"]["pods"],
                    self.fixtures,
                    {},
                ),
            )
            receipt["cachedImages"] = self.staged
            self.publish("controller-admission")
        return builtins

    def _start_controllers(self, plan: Plan) -> None:
        target, receipt, probes = self.target, self.receipt, self.provider.probes
        groups, issuer, certificates, storage, release, barman_service = (
            plan.groups,
            plan.issuer,
            plan.certificates,
            plan.storage,
            plan.release,
            plan.service,
        )
        with failure.phase("certificate-apis", "dependency-failure"):
            self.checkpoint()
            self.provider.controllers.install_support(target, groups["cert-manager"])
        for name in resources.STARTUP[:3]:
            self.start(name)
        with failure.phase("certificate-issuance", "dependency-failure"):
            self.checkpoint()
            self.provider.controllers.install_support(target, groups["cnpg"])
            self.provider.controllers.install_support(target, groups["barman"])
            receipt["certificateAdmission"] = probes.certificate_admission(target, issuer)
            self.provider.controllers.create_objects(target, [issuer])
            receipt["issuer"] = probes.issuer_evidence(target, issuer)
            self.provider.controllers.create_objects(target, certificates)
            receipt["certificates"] = probes.certificate_evidence(target, certificates)
            self.publish("certificate-issuance")
        self.start("cnpg-controller-manager")
        with failure.phase("database-api-readiness", "dependency-failure"):
            self.checkpoint()
            self.provider.controllers.create_objects(target, [storage])
            receipt["cnpgAdmission"] = probes.cnpg_admission(
                target, postgres_image=release["images"]["postgres"]
            )
            self.publish("database-api-readiness")
        self.start("barman-cloud")
        with failure.phase("barman-plugin-readiness", "dependency-failure"):
            pod = self.active["barman-cloud"][1]
            receipt["barmanPluginDiscovery"] = probes.barman_service_evidence(
                target, barman_service, pod["uid"], pod["node"]
            )
            self.checkpoint()
            self.publish("barman-plugin-readiness")

    def _recover(self, plan: Plan) -> None:
        target, receipt, probes = self.target, self.receipt, self.provider.probes
        issuer, certificates, server, release, barman_service = (
            plan.issuer,
            plan.certificates,
            plan.certificates[-1],
            plan.release,
            plan.service,
        )
        for name in resources.STARTUP:
            self.restart(name)
            with failure.phase(f"recovery-{name}", "dependency-failure"):
                receipt["replacements"][name]["certificateAdmission"] = (
                    probes.certificate_admission(target, issuer)
                )
                receipt["replacements"][name]["cnpgAdmission"] = probes.cnpg_admission(
                    target, postgres_image=release["images"]["postgres"]
                )
                current = probes.certificate_evidence(target, certificates)
                if (
                    current != receipt["certificates"]
                    or probes.issuer_evidence(target, issuer) != receipt["issuer"]
                ):
                    raise ValueError(
                        "Original Barman Certificates or Issuer changed on controller restart"
                    )
                if name == "cert-manager":
                    certificate = probes.recovery_certificate(server)
                    probes.create_recovery_certificate(target, certificate)
                    receipt["postRestartCertificate"] = probes.certificate_evidence(
                        target, [certificate]
                    )
                if name == "cert-manager-cainjector":
                    receipt["postRestartCAInjection"] = probes.probe_ca_injection(target)
                if name == "barman-cloud":
                    pod = self.active[name][1]
                    discovery = probes.barman_service_evidence(
                        target, barman_service, pod["uid"], pod["node"]
                    )
                    if discovery["serviceUID"] != receipt["barmanPluginDiscovery"]["serviceUID"]:
                        raise ValueError("Barman plugin Service changed during controller restart")
                    receipt["replacements"][name]["pluginDiscovery"] = discovery
                self.checkpoint()
                self.peak(f"recovery-{name}", self.bounds["steady"])
                self.publish(f"recovery-{name}")

    def run(self) -> None:
        """Admit the reviewed releases and prove one replacement at a time."""
        target, prior, receipt = self.target, self.previous, self.receipt
        db = self.provider.database.assets
        with failure.phase("release-assets", "missing-prerequisite"):
            release, assets = self._assets()
            groups = db.render(target, assets, release=release)
            plan = _plan(groups, release, db.storage_class(target, release=release))
            self.manifests = resources.controllers(groups)
            self.bounds = self.provider.budget.rendered_bounds(
                target, groups, cilium=prior["resourceEnvelope"]["pods"], fixtures=self.fixtures
            )
            receipt.update(databaseArtifactPins=release, resourceEnvelope=self.bounds)
            self.publish("release-assets")
        builtins = self._admit(groups, assets, plan.storage)
        self._start_controllers(plan)
        self._recover(plan)
        with failure.phase("completion", "resource-admission-refused"):
            self.checkpoint()
            if len(self.provider.database.inventory(target, builtins)) != len(builtins):
                raise ValueError(
                    "Database capability lost a required resource during qualification"
                )
            self.peak("completion", self.bounds["steady"])
