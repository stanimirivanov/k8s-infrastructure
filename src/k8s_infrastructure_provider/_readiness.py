"""Observe controller and Workflow readiness through a target-bound kubectl runner."""

import json
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

_TIMEOUT = 300


@dataclass(frozen=True)
class Readiness:
    """Use the caller's private command runner and nest within its operation deadline."""

    run: Callable[[list[str]], str]
    deadline: Callable[[int], AbstractContextManager[None]]

    def workflow(self, namespace: str, name: str) -> None:
        """Observe only identity, deletion and phase. A failed fixture must stop immediately."""
        projection = (
            'jsonpath={.metadata.uid}{"|"}{.metadata.deletionTimestamp}{"|"}{.status.phase}'
        )
        args = ["-n", namespace, "get", "workflow", name, "-o", projection]
        timeout = ValueError("Neutral workflow did not succeed within 300s; fixture retained")
        self._observe(args, _workflow, timeout)

    def rollout(self, namespace: str, resource: str) -> None:
        """Let kubectl watch a supported rollout, including its initial synchronization."""
        with self.deadline(_TIMEOUT):
            self.run(["-n", namespace, "rollout", "status", resource, f"--timeout={_TIMEOUT}s"])

    def controller(self, item: dict[str, Any]) -> None:
        """Select the native rollout or the two-node Cilium OnDelete predicate."""
        name = item["metadata"]["name"]
        namespace = item["metadata"].get("namespace", "kube-system")
        if item["kind"] == "DaemonSet" and item["spec"]["updateStrategy"]["type"] == "OnDelete":
            args = ["-n", namespace, "get", "daemonset", name, "-o", "json"]
            timeout = TimeoutError(
                f"Cilium DaemonSet {name} did not reach exactly two available Pods"
            )
            self._observe(args, _on_delete, timeout)
        else:
            self.rollout(namespace, f"{item['kind'].lower()}/{name}")

    def _observe(
        self,
        args: list[str],
        inspect: Callable[[str], tuple[str, bool]],
        timeout: Exception,
    ) -> None:
        identity = None
        end = time.monotonic() + _TIMEOUT
        with self.deadline(_TIMEOUT):
            while time.monotonic() < end:
                uid, ready = inspect(self.run(args))
                if not uid or identity not in (None, uid):
                    raise ValueError(
                        "Resource identity changed or deleting; inspect retained fixture"
                    )
                identity = uid
                remaining = end - time.monotonic()
                if remaining <= 0:
                    break
                if ready:
                    return
                time.sleep(min(2, remaining))
        raise timeout


def _workflow(output: str) -> tuple[str, bool]:
    match output.split("|"):
        case [uid, "", phase]:
            if phase in ("Failed", "Error"):
                raise ValueError(f"Neutral workflow ended {phase}; inspect retained fixture")
            return uid, phase == "Succeeded"
        case _:
            return "", False


_TWO_NODES = (
    "desiredNumberScheduled",
    "currentNumberScheduled",
    "numberReady",
    "numberAvailable",
    "updatedNumberScheduled",
)


def _on_delete(output: str) -> tuple[str, bool]:
    try:
        live = json.loads(output)
        metadata = live["metadata"]
        status = live.get("status", {})
        uid = metadata["uid"]
        if not isinstance(uid, str) or metadata.get("deletionTimestamp"):
            return "", False
        generation = metadata["generation"]
        ready = (
            type(generation) is int
            and generation > 0
            and status.get("observedGeneration") == generation
            and all(status.get(key) == 2 for key in _TWO_NODES)
            and status.get("numberMisscheduled", 0) == 0
        )
        return uid, ready
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("Invalid DaemonSet observation; output withheld") from None
