"""Bind the reviewed startup order and staging pins to rendered controllers."""

from __future__ import annotations

from typing import Any, Protocol

from .. import reference  # noqa: TID252  Use the selected archive.

type Document = dict[str, Any]


class Namespaces(Protocol):
    @property
    def gitops(self) -> str: ...
    @property
    def controllers(self) -> str: ...


ARGO = "quay.io/argoproj/argocd:v3.5.2"
DEX = "ghcr.io/dexidp/dex:v2.45.1"
REDIS = "public.ecr.aws/docker/library/redis:8.2.3-alpine"
CLI = "quay.io/argoproj/argocli:v4.1.5"
WORKFLOW = "quay.io/argoproj/workflow-controller:v4.1.5"
EXECUTOR = "quay.io/argoproj/argoexec:v4.1.5"

# Linux amd64 child manifests, verified against each public registry.
IMAGES = {
    ARGO: "478701ca1208502315ae55eecb50180292739f6b579d4bbfa9015a43e7c71e68",
    DEX: "f5f9fb373188b0f701b80edd68b3f4745ced69306c9d382999f11b7774335a98",
    REDIS: "e499175dfb27569cd40010c2eee346113db95fdd0efc88ab9fd70a9e807f4542",
    CLI: "12d83a550dbc0e070c09378802941dc16d1a55bcc0aaa00b3f80c34b0df536ec",
    WORKFLOW: "67b446fa9aa6844383b831afc34fd65231b033a8586a35652dfb364aaf35fa03",
    EXECUTOR: "e9f41adeb7b90a8549036e7c48421eb0e5c134a0151e6a56c45c66553b314ff9",
}

# Start dependencies first and restore consumer desired-state controllers last.
CONTROLLERS = (
    "argocd-redis",
    "argocd-repo-server",
    "argocd-dex-server",
    "argocd-server",
    "argocd-notifications-controller",
    "workflow-controller",
    "argo-server",
    "argocd-applicationset-controller",
    "argocd-application-controller",
)


def selection() -> dict[str, str]:
    return {image: f"{image}@sha256:{digest}" for image, digest in IMAGES.items()}


def required_images() -> tuple[str, ...]:
    """Return immutable worker images for the nine controller Pods."""
    return tuple(pin for image, pin in selection().items() if image != EXECUTOR)


def controller_names(delegation: Namespaces) -> dict[str, tuple[str, str]]:
    return {
        name: (
            "StatefulSet" if name == "argocd-application-controller" else "Deployment",
            delegation.gitops if name.startswith("argocd-") else delegation.controllers,
        )
        for name in CONTROLLERS
    }


def controller_documents(delegation: Namespaces, documents: list[Document]) -> list[Document]:
    """Reject extra or missing workloads and return dependency order."""
    expected = [(kind, name, ns) for name, (kind, ns) in controller_names(delegation).items()]
    workloads = [item for item in documents if item["kind"] in {"Deployment", "StatefulSet"}]
    indexed = {reference(item): item for item in workloads}
    if len(workloads) != len(expected) or indexed.keys() != set(expected):
        raise ValueError("Minimal-demo Argo workload inventory differs from reviewed releases")
    return [indexed[key] for key in expected]
