"""Verify the admitted Pod authority and exact per-node CRI identities."""

import re
from typing import Any

from .. import contains  # noqa: TID252  Use the selected provider revision.

type Document = dict[str, Any]


def owner_uid(item: Document) -> str | None:
    """Require at most one controlling UID."""
    owners: list[str] = [
        owner["uid"]
        for owner in item["metadata"].get("ownerReferences", [])
        if owner.get("controller") is True
    ]
    if len(owners) > 1:
        raise ValueError("Ambiguous controlling owner in the installed network inventory")
    return next(iter(owners), None)


_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def _finished(observed: Document, started: str, name: str) -> str:
    finished: str = observed.get("finishedAt", "")
    if (
        observed.get("exitCode") != 0
        or observed.get("reason") == "OOMKilled"
        or not _STAMP.fullmatch(finished)
        or finished < started
    ):
        raise ValueError(f"Initializer {name} did not complete successfully")
    return finished


def _container(
    container: Document, snapshot: Document, staged: Document, stage: str, finished: str
) -> Document:
    name = container["name"]
    initial = stage == "init"
    observed = snapshot.get("state", {}).get("terminated" if initial else "running", {})
    started = observed.get("startedAt", "")
    if (
        snapshot.get("restartCount") != 0
        or snapshot.get("lastState")
        or not _STAMP.fullmatch(started)
        or started < finished
    ):
        raise ValueError(f"Incomplete, restarted or changed network container evidence for {name}")
    image = snapshot.get("imageID", "")
    identity = re.sub(r"^(?:containerd|docker-pullable)://", "", image)
    admitted = staged.get(container["image"], {})
    if not identity or identity not in {admitted.get("configDigest"), admitted.get("repoDigest")}:
        raise ValueError(f"Network container {name} did not run the staged image on its node")
    result = {"imageID": image, "startedAt": started, "restartCount": 0}
    if initial:
        result.update(exitCode=0, finishedAt=_finished(observed, started, name))
    elif snapshot.get("ready") is not True:
        raise ValueError(f"Network container {name} is unready")
    return result


def completed_containers(pod: Document, bounds: Document, staged: Document) -> Document:
    """Bind each regular and init status to its admitted image and startup order."""
    status = pod["status"]
    spec = pod["spec"]
    actual: Document = {}
    for group, field in (
        ("containers", "containerStatuses"),
        ("initContainers", "initContainerStatuses"),
    ):
        reports = status.get(field, [])
        if len(reports) != len(spec.get(group, [])) or {c["name"] for c in reports} != {
            c["name"] for c in spec.get(group, [])
        }:
            raise ValueError("Network Pod never reached complete ready state")
        actual.update({c["name"]: c for c in reports})
    if (
        status["phase"] != "Running"
        or not any(
            c.get("type") == "Ready" and c.get("status") == "True"
            for c in status.get("conditions", [])
        )
        or set(actual) != set(bounds["containers"])
    ):
        raise ValueError("Network Pod never reached complete ready state")
    output: Document = {}
    finished = ""
    for container in [*spec.get("initContainers", []), *spec["containers"]]:
        name = container["name"]
        result = _container(
            container, actual[name], staged, bounds["containers"][name]["stage"], finished
        )
        output[name] = result
        finished = result.get("finishedAt", finished)
    return output


SERVICE_ACCOUNT_PATH = "/var/run/secrets/kubernetes.io/serviceaccount"
# The pinned ServiceAccount admission plugin adds this projection.
TOKEN_PROJECTION = {
    "defaultMode": 420,
    "sources": [
        {"serviceAccountToken": {"path": "token", "expirationSeconds": 3607}},
        {"configMap": {"name": "kube-root-ca.crt", "items": [{"key": "ca.crt", "path": "ca.crt"}]}},
        {
            "downwardAPI": {
                "items": [
                    {
                        "path": "namespace",
                        "fieldRef": {"apiVersion": "v1", "fieldPath": "metadata.namespace"},
                    }
                ]
            }
        },
    ],
}


def _mount(template: Document, pod: Document) -> Document | None:
    token_mount = None
    volumes = []
    for volume in pod.get("volumes", []):
        name = volume["name"]
        if (
            template.get("automountServiceAccountToken") is True
            and token_mount is None
            and re.fullmatch(r"kube-api-access-[a-z0-9]{5}", name)
            and volume == {"name": name, "projected": TOKEN_PROJECTION}
        ):
            token_mount = {"name": name, "mountPath": SERVICE_ACCOUNT_PATH, "readOnly": True}
        else:
            volumes.append(volume)
    if not contains(template.get("volumes", []), volumes):
        raise ValueError("Network Pod volume authority differs from the reviewed specification")

    return token_mount


def _authority(expected: Document, actual: Document, token_mount: Document | None) -> None:
    wanted_mounts = expected.get("volumeMounts", [])
    if token_mount and all(mount["mountPath"] != SERVICE_ACCOUNT_PATH for mount in wanted_mounts):
        wanted_mounts = [*wanted_mounts, token_mount]
    mounts = [{"readOnly": False, **mount} for mount in actual.get("volumeMounts", [])]
    if (
        expected["name"] != actual["name"]
        or expected.get("securityContext", {}) != actual.get("securityContext", {})
        or mounts != [{"readOnly": False, **mount} for mount in wanted_mounts]
        or any(
            not contains(expected.get(field, []), actual.get(field, []))
            for field in ("args", "command", "env", "envFrom", "volumeDevices")
        )
    ):
        raise ValueError("Network container authority differs from the reviewed specification")


def verify_pod_authority(template: Document, pod: Document) -> None:
    """Admit only the pinned ServiceAccount projection beyond declared authority."""
    defaults = {
        "hostNetwork": False,
        "hostPID": False,
        "hostIPC": False,
        "hostUsers": True,
        "shareProcessNamespace": False,
        "serviceAccountName": "default",
        "automountServiceAccountToken": None,
        "securityContext": {},
        "imagePullSecrets": [],
    }
    if any(
        template.get(key, default) != pod.get(key, default) for key, default in defaults.items()
    ):
        raise ValueError("Network Pod authority differs from the reviewed specification")

    token_mount = _mount(template, pod)
    for group in ("containers", "initContainers"):
        for expected, actual in zip(template.get(group, []), pod.get(group, []), strict=True):
            _authority(expected, actual, token_mount)
