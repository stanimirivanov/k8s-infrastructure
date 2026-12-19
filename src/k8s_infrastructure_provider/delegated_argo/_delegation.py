"""Pure, bounded consumer delegation and immutable controller asset selection."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from ..isolated import Target, compat  # noqa: TID252  Use the selected archive.

read_bounded = compat.read_bounded
LABEL = compat.LABEL
OWNER = "k8s-infrastructure"


@dataclass(frozen=True)
class Delegation:
    """Public operator-reviewed authority; never credentials or workload desired state."""

    consumer: str
    workload_namespaces: tuple[str, ...]
    approved_templates: tuple[str, ...]
    database_namespaces: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        compat.validate_consumer(self.consumer)
        if len(set(self.database_namespaces)) != len(self.database_namespaces) or not set(
            self.database_namespaces
        ) <= set(self.workload_namespaces):
            raise ValueError("Database namespaces must be distinct opted-in workload namespaces")
        for values in (self.workload_namespaces, self.approved_templates):
            if not 1 <= len(values) <= 16 or len(set(values)) != len(values):
                raise ValueError("Delegation requires one to sixteen distinct names per boundary")
            if any(not re.fullmatch(r"[a-z][a-z0-9-]{0,61}[a-z0-9]", value) for value in values):
                raise ValueError("Delegation names must be ordinary bounded DNS labels")
        if any(
            not name.startswith(f"{self.consumer}-")
            or name in {self.gitops, self.controllers, self.managed}
            for name in self.workload_namespaces
        ):
            raise ValueError("Workload namespaces must be separate and consumer-prefixed")

    @property
    def gitops(self) -> str:
        """Return the Argo CD system namespace."""
        return f"{self.consumer}-gitops-system"

    @property
    def controllers(self) -> str:
        """Return the Workflows system namespace."""
        return f"{self.consumer}-workflow-system"

    @property
    def managed(self) -> str:
        """Return the release namespace."""
        return f"{self.consumer}-releases"

    @property
    def digest(self) -> str:
        """Bind namespace grants and templates in review order."""
        value = [self.consumer, self.workload_namespaces, self.approved_templates]
        if self.database_namespaces:
            value.append(self.database_namespaces)
        return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def load_delegation(path: Path, target: Target) -> Delegation:
    """Read only bounded, public delegation fields for this consumer."""
    value = json.loads(read_bounded(path))
    if (
        not isinstance(value, dict)
        or set(value)
        not in (
            {"consumer", "workloadNamespaces", "approvedTemplates"},
            {"consumer", "workloadNamespaces", "approvedTemplates", "databaseNamespaces"},
        )
        or value["consumer"] != target.consumer
        or any(
            not isinstance(value[key], list)
            or not all(isinstance(name, str) for name in value[key])
            for key in ("workloadNamespaces", "approvedTemplates")
        )
        or (
            "databaseNamespaces" in value
            and (
                not isinstance(value["databaseNamespaces"], list)
                or not all(isinstance(name, str) for name in value["databaseNamespaces"])
            )
        )
    ):
        raise ValueError(
            "Delegation must select the exact consumer and public namespace/template lists"
        )
    return Delegation(
        target.consumer,
        tuple(value["workloadNamespaces"]),
        tuple(value["approvedTemplates"]),
        tuple(value.get("databaseNamespaces", ())),
    )


def labels(delegation: Delegation, *, shared: bool = False) -> dict[str, str]:
    """Distinguish shared API ownership from consumer authority."""
    return {
        "app.kubernetes.io/managed-by": OWNER,
        "k8s-infrastructure.io/capability": "delegated-argo",
        "k8s-infrastructure.io/delegation": "shared" if shared else delegation.digest[:32],
        **({} if shared else {LABEL: delegation.consumer}),
    }
