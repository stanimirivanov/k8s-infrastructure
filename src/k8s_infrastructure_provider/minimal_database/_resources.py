"""Account serial startup and drained replacements in the retained Cilium budget."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ..isolated import Target  # noqa: TID252  Use the selected archive.

type Document = dict[str, Any]
STARTUP = (
    "cert-manager-webhook",
    "cert-manager-cainjector",
    "cert-manager",
    "cnpg-controller-manager",
    "barman-cloud",
)


def controllers(groups: Document) -> Document:
    """Index Deployments without collapsing duplicate names."""
    selected = {
        item["metadata"]["name"]: item
        for group in groups.values()
        for item in group
        if item["kind"] == "Deployment"
    }

    if len(selected) != sum(
        item["kind"] == "Deployment" for group in groups.values() for item in group
    ):
        raise ValueError("Duplicate minimal-demo database controller")
    return selected


def required_images(groups: Document) -> dict[str, list[str]]:
    """Select every worker image, including initializers."""
    images: set[str] = set()
    for item in controllers(groups).values():
        pod = item["spec"]["template"]["spec"]
        images.update(c["image"] for c in [*pod["containers"], *pod.get("initContainers", [])])
    return {"control-plane": [], "worker": sorted(images)}


class _Ledger(Protocol):
    @property
    def CONTROLLERS(self) -> tuple[str, ...]: ...

    @property
    def EXTRA_MEMORY(self) -> int: ...

    def selection(self) -> Document: ...
    def pod_bounds(self, spec: Document) -> Document: ...
    def fixture_bounds(self, documents: list[Document]) -> dict[str, list[Document]]: ...
    def stage_fit_with_envelopes(
        self,
        envelopes: dict[str, dict[str, int]],
        stages: dict[str, Document],
        *,
        fixtures: dict[str, list[Document]],
    ) -> Document: ...


@dataclass
class Budget:
    """Bind stage accounting to the selected profile and neutral fixtures."""

    envelopes: Callable[[Target], dict[str, dict[str, int]]]
    workloads: Callable[[Target], list[Document]]

    ledger: _Ledger

    def stage_fit(
        self,
        target: Target,
        cilium: Document,
        fixtures: list[Document],
        active: Document,
        starting: str | None = None,
    ) -> Document:
        """Charge startup overlap only to the controller being started."""
        by_role = self.ledger.fixture_bounds(fixtures)
        for name, bounds in active.items():
            steady = bounds["steadyLimits"]["memory"]
            peak = bounds["effectiveLimits"]["memory"]
            if peak - steady > self.ledger.EXTRA_MEMORY:
                raise ValueError(f"{name} initialization exceeds the reviewed memory allowance")
            by_role["worker"].append(
                {
                    **bounds,
                    "effectiveLimits": {
                        **bounds["effectiveLimits"],
                        "memory": peak if name == starting else steady,
                    },
                }
            )
        return self.ledger.stage_fit_with_envelopes(
            self.envelopes(target), cilium, fixtures=by_role
        )

    def rendered_bounds(
        self,
        target: Target,
        groups: Document,
        *,
        cilium: Document | None = None,
        fixtures: list[Document] | None = None,
    ) -> Document:
        """Report serial startup, steady and stop-before-start bounds."""
        if cilium is None:
            selection = self.ledger.selection()
            cilium = {
                name: self.ledger.pod_bounds(
                    {
                        "containers": [{"name": name, "resources": selection["main"][name]}],
                        "initContainers": [
                            {"name": init, "resources": resources}
                            for init, resources in selection["init"].items()
                            if name == "cilium"
                        ],
                    }
                )
                for name in self.ledger.CONTROLLERS
            }
        fixtures = self.workloads(target) if fixtures is None else fixtures
        manifests = controllers(groups)
        if set(manifests) != set(STARTUP):
            raise ValueError("Unexpected minimal-demo database controller inventory")
        bounds = {
            name: self.ledger.pod_bounds(manifests[name]["spec"]["template"]["spec"])
            for name in STARTUP
        }
        return {
            "pods": bounds,
            "startupByController": {
                name: self.stage_fit(
                    target, cilium, fixtures, dict(list(bounds.items())[:index]), name
                )
                for index, name in enumerate(STARTUP, 1)
            },
            "steady": self.stage_fit(target, cilium, fixtures, bounds),
            "oneReplacementByController": {
                name: self.stage_fit(target, cilium, fixtures, bounds, name) for name in STARTUP
            },
        }


__all__ = ["Budget", "STARTUP", "required_images", "controllers"]
