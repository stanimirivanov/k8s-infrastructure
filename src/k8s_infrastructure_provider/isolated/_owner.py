"""Read the isolated kind ownership record and its companion configuration."""

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .. import records  # noqa: TID252  Use the selected archive decoder.


@dataclass(frozen=True)
class OwnerFiles:
    """Bind the selected target's checked paths, bounded reader and profile."""

    path: Callable[[str], Path]
    read: Callable[[Path, int], bytes]
    identity: dict[str, str]
    configuration: dict[str, Any]

    fields = frozenset({"nonce", "endpoint", "phase", "nodeIds", "incarnation"})
    phases = frozenset({"creating", "provisioned", "ready", "partial", "deleting"})

    maximum = 16384

    @staticmethod
    def decode(source: bytes | str) -> dict[str, Any]:
        """Require one unambiguous owner object before interpreting lifecycle or transition data."""
        try:
            record = records.decode_json(source)
        except (ValueError, RecursionError):
            raise ValueError(
                "Invalid ownership JSON; inspect the original private owner and configuration"
            ) from None
        if not isinstance(record, dict):
            raise ValueError("Expected ownership object; inspect the original private owner")
        return record

    def load(self, *, final_cleanup: bool = False) -> dict[str, Any]:
        """Only a deleting owner can outlive both credentials and configuration."""
        record = self.decode(self.read(self.path("owner.json"), self.maximum))
        if (
            set(record) != set(self.identity) | self.fields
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


def validate_incarnation(name: str, record: dict[str, Any]) -> None:
    """Check the recorded UID and both immutable IDs without querying Docker."""
    if not isinstance(record["incarnation"], str):
        raise ValueError("Removal journal lacks a verified cluster incarnation")
    try:
        uuid.UUID(record["incarnation"])
    except ValueError:
        raise ValueError("Invalid removal journal incarnation") from None
    nodes = record["nodeIds"]
    if set(nodes) != {f"{name}-control-plane", f"{name}-worker"}:
        raise ValueError("Removal journal lacks the complete verified node identity")
    if (
        any(
            not isinstance(node, str) or not re.fullmatch("[a-f0-9]{64}", node)
            for node in nodes.values()
        )
        or len(set(nodes.values())) != 2
    ):
        raise ValueError("Invalid immutable node identity in removal journal")
