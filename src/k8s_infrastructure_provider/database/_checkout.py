"""Bind the registered checkout to the common database installer and reviewed files."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import reference  # noqa: TID252  Use the selected archive.
from ..assets import compat  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ._assets import CONTROLLERS
from ._operations import BUILTINS, Database
from ._pins import CHECKOUT_SUT, checkout_selection

type Document = dict[str, Any]
type Key = tuple[str, str, str | None]
POSTGRES_SELECTION = Path("clusters/local-kind/kind-perfeng-checkout/database.json")


@dataclass(frozen=True)
class Selection:
    """Keep the original reviewed images, ordered manifests and inherited driver together."""

    reviewed: Document
    groups: dict[str, list[Document]]
    documents: list[Document]
    driver: list[Document]

    @property
    def postgres_image(self) -> str:
        """Return the pinned PostgreSQL 17 image."""
        return str(self.reviewed["images"]["postgres"])

    @property
    def node(self) -> str:
        """Select the checkout worker reserved for persistence fixtures."""
        return str(self.reviewed["placement"]["postgresAndRetentionFixtures"])

    @property
    def selector(self) -> dict[str, str]:
        """Place PostgreSQL and the retention probe on the same SUT."""
        return CHECKOUT_SUT.copy()


@dataclass(frozen=True)
class Checkout:
    """Use the verified registered connection without adopting or repairing existing objects."""

    database: Database
    network_release: Path
    remaining_timeout: Callable[[int], int]

    def prepare(self, target: Target) -> Selection:
        """Validate all declarations before starting the bounded asset worker."""
        assets = self.database.assets
        data = assets.release_bytes()
        release = assets.selection(data)
        reviewed = checkout_selection(
            compat.read_release_declaration(assets.root / POSTGRES_SELECTION),
            release,
            compat.read_release_declaration(self.network_release),
            target.name,
        )
        verified = assets.download_bounded(data, timeout=self.remaining_timeout(180))
        groups = assets.render(target, verified, release=release, worker_labels=CHECKOUT_SUT)
        documents = [item for group in groups.values() for item in group] + [
            assets.storage_class(target, release=release)
        ]
        return Selection(reviewed, groups, documents, verified["kind-storage"])

    def require_vacant(self, target: Target, selected: Selection) -> None:
        """Stop a partial installation before further mutations."""
        builtins = [item for item in selected.documents if item["kind"] in BUILTINS]
        if self.database.inventory(target, builtins):
            raise ValueError("Checkout database resources already exist; inspect before recovery")

    def storage_capacity(
        self, target: Target, selected: Selection, *, docker_host: str
    ) -> Document:
        """Verify the inherited driver and backing space on the selected node."""
        return self.database.verify_driver(
            target, selected.driver, docker_host=docker_host, worker=selected.node
        )

    def install(
        self,
        target: Target,
        selected: Selection,
        capacity: Document,
        record_created: Callable[[Document], None],
    ) -> Document:
        """Create only fresh identities, journaling each successful response."""
        return self.database.install_rendered(
            target,
            selected.groups,
            selected.documents,
            capacity,
            source={},
            record_created=record_created,
        )

    def verify(self, target: Target, selected: Selection, recorded: dict[Key, str]) -> None:
        """Observe the original objects without applying replacements."""
        actual = self.database.inventory(target, selected.documents)
        if len(actual) != len(selected.documents) or any(
            not recorded.get(key) or item["metadata"]["uid"] != recorded[key]
            for key, item in actual.items()
        ):
            raise ValueError(
                "Qualified checkout database ownership differs from the private receipt"
            )
        self.database.observe(target, selected.documents, {}, source={})

    def deployments(self, target: Target, selected: Selection) -> list[tuple[Document, str]]:
        """Pair all five reviewed controllers with their live Deployment identities."""
        items = [item for item in selected.documents if item["kind"] == "Deployment"]
        if sorted(item["metadata"]["name"] for item in items) != sorted(CONTROLLERS):
            raise ValueError("Database capability resource missing or unexpected controller")
        actual = self.database.inventory(target, items)
        return [(item, actual[reference(item)]["metadata"]["uid"]) for item in items]
