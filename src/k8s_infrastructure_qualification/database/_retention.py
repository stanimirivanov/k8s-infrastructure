"""Reserve an exact retained volume for a replacement claim before readback."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from ._probes import POD_UID_ENV, Probes, Target

type Document = dict[str, Any]


class Reservation(TypedDict):
    """Bind the node, probe and creation journal to this retention operation."""

    node: str
    node_selector: dict[str, str] | None
    record_created: Callable[[Document], None]
    probe_image: str


@dataclass(frozen=True)
class Rebind[T: Target]:
    """Keep the original and replacement claims on the selected node."""

    probes: Probes[T]
    target: T
    namespace: str
    options: Reservation

    def _create(self, item: Document) -> Document:
        actual = self.probes.create_identified(self.target, item)
        self.options["record_created"](actual)
        return actual

    def _mount(self, claim: Document) -> tuple[Document, Document]:
        self.probes.get_identified(self.target, self.namespace, "pvc", claim)
        manifest = self.probes.probe_pod(
            self.target,
            self.namespace,
            claim["metadata"]["name"],
            node_selector=self.options["node_selector"],
            image=self.options["probe_image"],
        )
        manifest["spec"]["containers"][0]["env"] = [POD_UID_ENV]
        pod = self._create(manifest)
        self.probes.kube(
            self.target,
            [
                "-n",
                self.namespace,
                "wait",
                "--for=condition=Ready",
                "pod/retention-probe",
                "--timeout=180s",
            ],
        )
        volume = self.probes.bound_volume(
            self.target,
            self.probes.get_identified(self.target, self.namespace, "pvc", claim),
            node=self.options["node"],
        )
        self.probes.get_identified(self.target, self.namespace, "pod", pod)
        return pod, volume

    def _exec(self, pod: Document, script: str, *args: str) -> str:
        return self.probes.kube(
            self.target,
            [
                "-n",
                self.namespace,
                "exec",
                pod["metadata"]["name"],
                "--",
                "sh",
                "-ec",
                'test "$FIXTURE_POD_UID" = "$1"; shift; ' + script,
                "--",
                pod["metadata"]["uid"],
                *args,
            ],
        ).strip()

    def run(self, marker: str) -> Document:
        """Read the exact marker after owner deletion and guarded rebind."""
        owner = self._create(
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": "neutral-consumer-instance", "namespace": self.namespace},
                "data": {"fixture": "retention-only"},
            }
        )
        claim = self.probes.pvc(self.namespace, "retention-data")
        claim["metadata"]["ownerReferences"] = [
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "name": owner["metadata"]["name"],
                "uid": owner["metadata"]["uid"],
            }
        ]
        old_claim = self._create(claim)
        pod, volume = self._mount(old_claim)
        self.options["record_created"](volume)
        self.probes.get_identified(self.target, self.namespace, "configmap", owner)
        self._exec(pod, 'printf "%s" "$1" > /data/marker; sync', marker)
        self.probes.uid_delete(self.target, pod)
        self.probes.kube(
            self.target,
            ["-n", self.namespace, "wait", "--for=delete", "pod/retention-probe", "--timeout=120s"],
        )
        self.probes.get_identified(self.target, self.namespace, "pvc", old_claim)
        self.probes.uid_delete(self.target, owner)
        self.probes.kube(
            self.target,
            ["-n", self.namespace, "wait", "--for=delete", "pvc/retention-data", "--timeout=120s"],
        )
        volume_metadata = volume["metadata"]
        self.probes.kube(
            self.target,
            [
                "wait",
                "--for=jsonpath={.status.phase}=Released",
                "pv/" + volume_metadata["name"],
                "--timeout=90s",
            ],
        )

        # Create first. A name collision must stop before any volume patch.
        replacement = self._create(
            self.probes.pvc(self.namespace, "retained-read", volumeName=volume_metadata["name"])
        )
        new_claim = self.probes.get_identified(self.target, self.namespace, "pvc", replacement)[
            "metadata"
        ]
        self._reserve(volume_metadata, old_claim, new_claim)
        pod, rebound = self._mount(replacement)
        if rebound["metadata"]["uid"] != volume_metadata["uid"]:
            raise ValueError("Rebound neutral volume identity differs")
        if self._exec(pod, "cat /data/marker") != marker:
            raise ValueError("Retained PV lost its neutral marker")
        return {
            "ownerAndPVCDeletion": "retained data read after explicit UID-checked rebind",
            "volumeUID": volume_metadata["uid"],
            "oldClaimUID": old_claim["metadata"]["uid"],
            "reboundClaimUID": new_claim["uid"],
            "node": self.options["node"],
        }

    def _reserve(self, volume_metadata: Document, old_claim: Document, new_claim: Document) -> None:
        patch = [
            {"op": "test", "path": "/metadata/uid", "value": volume_metadata["uid"]},
            {"op": "test", "path": "/spec/claimRef/uid", "value": old_claim["metadata"]["uid"]},
            {"op": "test", "path": "/status/phase", "value": "Released"},
            {
                "op": "replace",
                "path": "/spec/claimRef",
                "value": {
                    "apiVersion": "v1",
                    "kind": "PersistentVolumeClaim",
                    "namespace": self.namespace,
                    "name": new_claim["name"],
                    "uid": new_claim["uid"],
                },
            },
        ]
        self.probes.kube(
            self.target,
            ["patch", "pv", volume_metadata["name"], "--type=json", "-p", json.dumps(patch)],
        )
