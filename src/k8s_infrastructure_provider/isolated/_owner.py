"""Read the isolated kind ownership record and its companion configuration."""

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class OwnerFiles:
    """Bind the selected target's checked paths, bounded reader and profile."""

    path: Callable[[str], Path]
    read: Callable[[Path, int], bytes]
    identity: dict[str, str]
    configuration: dict[str, Any]

    fields = frozenset({"nonce", "endpoint", "phase", "nodeIds", "incarnation"})
    phases = frozenset({"creating", "provisioned", "ready", "partial", "deleting"})

    def load(self, *, final_cleanup: bool = False) -> dict[str, Any]:
        """Only a deleting owner can outlive both credentials and configuration."""
        record = json.loads(self.read(self.path("owner.json"), 16384))
        if (
            not isinstance(record, dict)
            or set(record) != set(self.identity) | self.fields
            or any(record.get(key) != value for key, value in self.identity.items())
            or not isinstance(record.get("phase"), str)
            or record["phase"] not in self.phases
            or not isinstance(record.get("nodeIds"), dict)
        ):
            raise ValueError("Consumer ownership/profile/context mismatch")
        try:
            uuid.UUID(record["nonce"])
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError("Invalid consumer creation identity") from error
        config = self.path("kind.yaml")
        if (
            final_cleanup
            and record["phase"] == "deleting"
            and not config.exists()
            and not self.path("kubeconfig").exists()
        ):
            return record
        if yaml.safe_load(self.read(config, 65536)) != self.configuration:
            raise ValueError("Consumer configuration changed after reservation")
        return record
