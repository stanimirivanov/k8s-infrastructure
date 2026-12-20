"""Install Cilium in bounded stages and recheck the original Pods after probes."""

from contextlib import AbstractContextManager
from typing import Protocol

from .. import runtime  # noqa: TID252  Use the selected archive.
from ..assets import compat as assets_api  # noqa: TID252  Use the selected archive.
from ..image_staging import NodeImages  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..network import compat, resources  # noqa: TID252  Use the selected archive.
from ._attempt import NetworkRun, attempt, save_receipt
from ._inventory import Controllers, Inventory
from ._pods import Document

type Installation = tuple[Controllers, Document, list[Document]]


class _Workloads(Protocol):
    def __call__(self, target: Target, *, images: Document) -> list[Document]: ...


class MinimalNetwork(Inventory):
    """Continue the selected cold bootstrap without replacing an existing CNI."""

    def attempt(
        self, target: Target, request: Document, host_id: str
    ) -> AbstractContextManager[NetworkRun]:
        """Retain the private result on success, refusal or interruption."""
        return attempt(self.bootstrap, target, request, host_id)

    def staged_images(
        self, target: Target, journals: list[Document], images: dict[str, list[str]]
    ) -> Document:
        """Read exact repository and configuration identities on each original node."""
        native = NodeImages(self.bootstrap)
        return {
            journal["name"]: {
                image: native.inspect_staged_image(target, journal, image)
                for image in sorted(images[journal["role"]])
            }
            for journal in journals
        }

    def cached_images(
        self,
        target: Target,
        journals: list[Document],
        controllers: Controllers,
        fixtures: list[Document],
    ) -> Document:
        """Require all probe and controller images before the first CNI write."""
        return self.staged_images(
            target, journals, resources.required_images(controllers, fixtures)
        )

    def _render(self, run: NetworkRun) -> tuple[list[Document], list[Document], Controllers]:
        assets = self.network.assets
        remaining = self.bootstrap.commands.remaining_timeout
        raw = assets_api.read_release_declaration(assets.release_file())
        if self.bootstrap.source_digest(network_release=raw) != run.receipt["artifactDigest"]:
            raise ValueError(
                "Network release inventory or executable source changed after admission"
            )
        pins = assets.selection(raw)
        chart, crds = assets.download_bounded(raw, timeout=remaining(180))
        shared, documents, bounds = assets.render_accounted(
            run.target, chart, crds, release=pins, timeout=remaining(60)
        )
        controllers = resources.controllers(documents)
        run.receipt.update(
            networkSelection=controllers["cilium"]["metadata"]["labels"][compat.SELECTION_LABEL],
            artifactPins=pins,
            resourceEnvelope=bounds,
        )
        return shared, documents, controllers

    def _foundation(self, run: NetworkRun) -> None:
        self.network.require_fresh_cni(run.target)
        self.guarded_foundation(run.target, run.receipt, set(), set())
        envelopes = self.network.assets.envelopes(run.target)
        self.record_peaks(
            run.target,
            run.journals,
            run.receipt,
            "pre-cilium",
            resources.stage_fit_with_envelopes(envelopes, {}),
        )
        save_receipt(run.path, run.receipt)

    def _startup(self, run: NetworkRun, controllers: Controllers) -> None:
        receipt = run.receipt
        bounds, staged = receipt["resourceEnvelope"], receipt["cachedImages"]
        installed: Controllers = {}
        evidence: Document = {}
        for name in resources.CONTROLLERS:
            with runtime.phase(f"startup-{name}", "resource-admission-refused"):
                run.headroom()
                self.guarded_foundation(run.target, receipt, set(installed), set())
                if (
                    installed
                    and self.controller_pods(run.target, installed, bounds["pods"], staged)
                    != evidence
                ):
                    raise ValueError(
                        "Previous Cilium instance changed before the next startup stage"
                    )
                item = controllers[name]
                self.network.apply_objects(run.target, [item])
                self.network.wait_controller(run.target, item)
                installed[name] = item
                following = self.controller_pods(run.target, installed, bounds["pods"], staged)
                if any(following.get(key) != value for key, value in evidence.items()):
                    raise ValueError("Previous Cilium instance changed during startup")
                evidence = following
                receipt["controllerPods"] = evidence
                self.record_peaks(
                    run.target, run.journals, receipt, name, bounds["startupByController"][name]
                )
                run.checkpoint(f"startup-{name}")

    def _ready(self, run: NetworkRun, shared: list[Document], documents: list[Document]) -> None:
        run.headroom()
        self.network.apply_objects(
            run.target, [item for item in documents if item["kind"] == "GatewayClass"]
        )
        self.network.observe(run.target, shared, documents)
        run.receipt["nodeAllocatable"] = self.network.lifecycle.runtime.read_readiness(
            run.target, wait=True
        )
        for namespace, name in (
            ("kube-system", "coredns"),
            ("local-path-storage", "local-path-provisioner"),
        ):
            self.network.kube(
                run.target,
                ["-n", namespace, "rollout", "status", f"deployment/{name}", "--timeout=60s"],
            )

    def install(self, run: NetworkRun, workloads: _Workloads) -> Installation:
        """Apply shared APIs, ordered controllers and GatewayClass, stopping at readiness."""
        with runtime.phase("network-assets", "missing-prerequisite"):
            shared, documents, controllers = self._render(run)
            fixtures = workloads(run.target, images=run.receipt["artifactPins"]["probes"])
        with runtime.phase("image-admission", "missing-prerequisite"):
            run.headroom()
            run.receipt["cachedImages"] = self.cached_images(
                run.target, run.journals, controllers, fixtures
            )
        with runtime.phase("foundation-admission", "resource-admission-refused"):
            self._foundation(run)
        with runtime.phase("network-apis", "dependency-failure"):
            run.headroom()
            self.network.install_apis(run.target, shared, documents, fresh=True)
            self.network.apply_objects(
                run.target,
                [
                    item
                    for item in documents
                    if item["kind"] not in {"Namespace", "DaemonSet", "Deployment", "GatewayClass"}
                ],
            )
        self._startup(run, controllers)
        with runtime.phase("network-readiness", "dependency-failure"):
            self._ready(run, shared, documents)
        return controllers, run.receipt["resourceEnvelope"]["pods"], fixtures

    def admit_fixtures(self, run: NetworkRun, installation: Installation) -> None:
        """Budget the neutral Pods including one possible controller replacement."""
        controllers, accounted, documents = installation
        run.headroom()
        fixtures: dict[str, list[Document]] = {role: [] for role in resources.ROLES}
        for item in documents:
            if item["kind"] == "Pod":
                spec = item["spec"]
                fixtures[spec["nodeSelector"][resources.ROLE]].append(resources.pod_bounds(spec))
        envelopes = self.network.assets.envelopes(run.target)
        run.receipt["fixtureResourceEnvelope"] = {
            "steady": resources.stage_fit_with_envelopes(envelopes, accounted, fixtures=fixtures),
            "oneReplacementByController": {
                name: resources.stage_fit_with_envelopes(
                    envelopes, accounted, next_controller=name, fixtures=fixtures
                )
                for name in resources.CONTROLLERS
            },
        }
        self.guarded_foundation(run.target, run.receipt, set(controllers), set())
        observed = self.controller_pods(
            run.target, controllers, accounted, run.receipt["cachedImages"]
        )
        if observed != run.receipt["controllerPods"]:
            raise ValueError("Cilium instance changed before traffic fixture admission")

    def verify_installed(self, run: NetworkRun, installation: Installation) -> None:
        """Recheck the same controller and fixture identities after both traffic phases."""
        controllers, accounted, documents = installation
        receipt, target = run.receipt, run.target
        staged, fixtures = receipt["cachedImages"], receipt["fixturePods"]
        self.guarded_foundation(
            target, receipt, set(controllers), {item["uid"] for item in fixtures.values()}
        )
        if (
            self.controller_pods(target, controllers, accounted, staged)
            != receipt["controllerPods"]
            or self.fixture_pods(target, documents, staged) != fixtures
        ):
            raise ValueError(
                "Controller or fixture changed during allowed/denied traffic qualification"
            )
        self.network.lifecycle.runtime.read_readiness(target)
        self.check_failure_events(target)
        self.record_peaks(
            target,
            run.journals,
            receipt,
            "fixture-traffic",
            receipt["fixtureResourceEnvelope"]["steady"],
        )
        run.verified = True
