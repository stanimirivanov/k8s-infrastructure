"""Bind kubectl requests to an explicit context and caller-owned deadline."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ._objects import reference


class _Command(Protocol):
    def __call__(self, args: list[str], *, input_data: bytes | None) -> str: ...


@dataclass(frozen=True)
class Kubectl:
    """Use the selected target's runner for all I/O and process supervision."""

    kubeconfig: Path
    context: str
    command: _Command

    def run(
        self,
        args: list[str],
        documents: list[dict[str, Any]] | None = None,
        *,
        request_timeout: int | None = 30,
        input_data: bytes | None = None,
    ) -> str:
        """Send a Kubernetes List or raw stdin. Native waits may supply their own timeout."""
        if documents is not None:
            if input_data is not None:
                raise ValueError("Select Kubernetes documents or raw input")
            input_data = json.dumps(
                {"apiVersion": "v1", "kind": "List", "items": documents}
            ).encode()
        prefix = ["kubectl", "--kubeconfig", str(self.kubeconfig), "--context", self.context]
        if request_timeout is not None:
            prefix.append(f"--request-timeout={request_timeout}s")
        return self.command([*prefix, *args], input_data=input_data)

    def create_identified(
        self, item: dict[str, Any], *, manager: str | None = None
    ) -> dict[str, Any]:
        """Accept exactly one created object with the requested identity and a UID."""
        flags = [] if manager is None else ["--field-manager=" + manager]
        response = json.loads(self.run(["create", *flags, "-f", "-", "-o", "json"], [item]))
        created = _single_object(response)
        uid = created["metadata"].get("uid")
        if (
            created.get("apiVersion") != item["apiVersion"]
            or reference(created) != reference(item)
            or not isinstance(uid, str)
            or not uid
        ):
            raise ValueError("Created Kubernetes fixture has an unexpected identity")
        return created


def _single_object(response: object) -> dict[str, Any]:
    if isinstance(response, dict) and "items" in response:
        items = response["items"]
        if not isinstance(items, list) or len(items) != 1:
            raise ValueError("Created Kubernetes fixture has an unexpected identity")
        response = items[0]
    match response:
        case {"kind": str(), "metadata": {"name": str()}} if isinstance(response, dict):
            return response
        case _:
            raise ValueError("Created Kubernetes fixture has an unexpected identity")
