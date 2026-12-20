"""Validate retained and disposable profile change requests."""

from __future__ import annotations

import copy
import re
import uuid
from dataclasses import dataclass, replace
from typing import Any

from .. import quantity, records  # noqa: TID252  Use the selected archive.
from ..capacity import policy  # noqa: TID252  Use the selected archive.
from ..isolated import (  # noqa: TID252  Use the selected archive.
    Profiles,
    Target,
    compat,
)

type Document = dict[str, Any]
TRANSITION_TEST_PROFILE = compat.TRANSITION_TEST_PROFILE
PREDECESSOR = "isolated-network-local"
SUCCESSOR = "isolated-network-full-local"
SUCCESSORS = (SUCCESSOR, TRANSITION_TEST_PROFILE)
FORMAT = "isolated-profile-transition.v1"
ROLES = ("control-plane", "worker")
STAGES = ("pending", "cap-intent", "write-intent", "restart-intent", "verified")
PHASES = ("prepared", "backups", "nodes", "finalizing", "complete")


digest = records.digest
encoded = records.encoded


def _hex(value: object, size: int) -> bool:
    return isinstance(value, str) and re.fullmatch(f"[a-f0-9]{{{size}}}", value) is not None


def _uuid(value: object) -> bool:
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def machine(value: object) -> dict[str, int]:
    """Normalize only the reviewed CPU and memory fields."""
    if not isinstance(value, dict) or set(value) != {"cpu", "memory"}:
        raise ValueError("Explicit CPU/memory capacity observation required")
    return {"cpu": quantity(value["cpu"], cpu=True), "memory": quantity(value["memory"])}


def _validate_header(value: Document, predecessor: str) -> None:
    expected = {
        "format",
        "operationId",
        "providerRevision",
        "predecessorDigest",
        "successorDigest",
        "incarnation",
        "nodes",
    }
    if (
        set(value) != expected
        or value["format"] != FORMAT
        or not _hex(value["operationId"], 32)
        or not _hex(value["providerRevision"], 40)
        or not _uuid(value["incarnation"])
        or value["predecessorDigest"] != predecessor
        or not isinstance(value["nodes"], dict)
        or set(value["nodes"]) != set(ROLES)
    ):
        raise ValueError("Transition request does not bind the reviewed identities and profiles")


@dataclass(frozen=True)
class Review:
    """Bind the request to the selected profile declarations and immutable identities."""

    profiles: Profiles
    FORMAT = FORMAT
    PHASES = PHASES
    ROLES = ROLES
    STAGES = STAGES
    PREDECESSOR = PREDECESSOR
    SUCCESSOR = SUCCESSOR
    SUCCESSORS = SUCCESSORS
    TRANSITION_TEST_PROFILE = TRANSITION_TEST_PROFILE
    digest = staticmethod(digest)
    encoded = staticmethod(encoded)
    machine = staticmethod(machine)

    def paired(self, target: Target, *, successor_profile: str = SUCCESSOR) -> Target:
        """Require the same kind configuration on both sides."""
        if target.profile != PREDECESSOR or successor_profile not in SUCCESSORS:
            raise ValueError("Only reviewed network-profile transition successors are supported")
        successor = replace(target, profile=successor_profile)
        if self.profiles.configuration(target) != self.profiles.configuration(successor):
            raise ValueError(
                "Transition would change kind configuration; separate migration required"
            )
        return successor

    def request_successor(self, target: Target, request: Document) -> Target:
        """Bind the reviewed digest to a permitted successor profile."""
        if not isinstance(request, dict):
            raise ValueError("A reviewed transition request is required")
        for profile in SUCCESSORS:
            if profile == TRANSITION_TEST_PROFILE and not target.consumer.startswith("qual-"):
                continue
            candidate = self.paired(target, successor_profile=profile)
            if request.get("successorDigest") == self.profiles.identity(candidate)["profileDigest"]:
                return candidate
        raise ValueError("Unreviewed successor digest or non-disposable test consumer")

    def validate_request(self, target: Target, value: Document) -> Document:
        """Bind the request to its reviewed predecessor evidence."""
        successor = self.request_successor(target, value)
        _validate_header(value, self.profiles.identity(target)["profileDigest"])
        for role, node in value["nodes"].items():
            self._validate_node(target, successor, role, node)
        for key in ("containerId", "uid"):
            if len({n[key] for n in value["nodes"].values()}) != 2:
                raise ValueError("Transition node identities must be distinct")
        return copy.deepcopy(value)

    def _validate_node(self, target: Target, successor: Target, role: str, node: Document) -> None:
        if (
            not isinstance(node, dict)
            or set(node)
            != {"containerId", "uid", "oldConfigSha256", "oldMachineCapacity", "newMachineCapacity"}
            or not _hex(node["containerId"], 64)
            or not _uuid(node["uid"])
            or not _hex(node["oldConfigSha256"], 64)
        ):
            raise ValueError("Transition requires original node IDs, UIDs and config hashes")
        for key, profile in (
            ("oldMachineCapacity", target.profile),
            ("newMachineCapacity", successor.profile),
        ):
            machine(node[key])
            policy.reservations(node[key], self.profiles.load_profile(name=profile)["nodes"][role])

    def desired_configuration(
        self, current: Document, node: Document, role: str, *, successor_profile: str = SUCCESSOR
    ) -> Document:
        """Rebase verified predecessor limits and retain other settings."""
        if successor_profile not in SUCCESSORS:
            raise ValueError("Unreviewed transition successor")
        old_budget = self.profiles.load_profile(name=PREDECESSOR)["nodes"][role]
        if policy.kubelet_configuration(current, node["oldMachineCapacity"], old_budget) != current:
            raise ValueError("Predecessor must already have the exact reviewed capacity policy")
        unreserved = current.copy()
        del unreserved["systemReserved"]
        del unreserved["kubeReserved"]
        desired = policy.kubelet_configuration(
            unreserved,
            node["newMachineCapacity"],
            self.profiles.load_profile(name=successor_profile)["nodes"][role],
        )
        if len(encoded(desired)) > 65536:
            raise ValueError("Transition configuration exceeds the bounded size")
        return desired

    def preview(self, target: Target, *, successor_profile: str = SUCCESSOR) -> Document:
        """Describe the exact profile pair without accessing state."""
        successor = self.paired(target, successor_profile=successor_profile)
        return {
            "format": FORMAT,
            "execution": "not-performed",
            "cluster": target.name,
            "context": target.context,
            "dockerContext": target.docker_context,
            "predecessor": self.profiles.identity(target),
            "successor": self.profiles.identity(successor),
            "minimumEngine": self.profiles.load_profile(name=successor.profile)["minimumEngine"],
            "schedulerEnvelopes": self.profiles.scheduler_envelopes(successor),
            "effects": "Explicit foundation-only journaled node enlargement, private versioned backups, guarded config writes and at most two kubelet restarts per execution; ownership finalized only after verification",
            "exclusions": [
                "engine resize/restart",
                "cluster replacement",
                "automatic rollback",
                "consumer activation",
            ],
            "liveQualification": "pending",
            **(
                {
                    "qualificationScope": "disposable memory-transition protocol only; CPU growth and full installation unqualified"
                }
                if successor.profile == TRANSITION_TEST_PROFILE
                else {}
            ),
        }
