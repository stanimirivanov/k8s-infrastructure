"""Render pinned upstream controllers with explicit namespace and permission scopes."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..assets import (  # noqa: TID252  Use the selected archive.
    render_argo_controllers,
    shared_argo_apis,
)
from ._delegation import Delegation, labels
from ._policy import admission, binding, delegated_roles, resource, stamp

type Document = dict[str, Any]


@dataclass(frozen=True)
class Renderer:
    """Compose the reviewed overlays with the selected namespace grants."""

    fence: Callable[[Delegation], list[Document]]

    def render(
        self,
        delegation: Delegation,
        assets: dict[str, list[Document]],
        *,
        networking: bool = False,
        minimal: bool = False,
    ) -> tuple[list[Document], list[Document]]:
        """Never install the cluster-wide CD manifest; extract only its three CRDs."""
        shared = shared_argo_apis(assets["argocd-apis"], workflows=False)
        shared += shared_argo_apis(assets["workflows"], workflows=True)
        for item in shared:
            item["metadata"].setdefault("labels", {}).update(labels(delegation, shared=True))
        documents = [
            resource("Namespace", namespace, None)
            for namespace in (delegation.gitops, delegation.controllers)
        ]
        documents += controllers(
            assets["argocd"], delegation.gitops, delegation, workflows=False, minimal=minimal
        )
        documents += controllers(
            assets["workflows"], delegation.controllers, delegation, workflows=True, minimal=minimal
        )
        documents += delegated_roles(delegation, networking=networking)
        documents += admission(
            delegation,
            next(item for item in shared if item["metadata"]["name"] == "workflows.argoproj.io"),
        )
        if minimal:
            # Minimal-demo workload authority is separately reviewed and must not
            # inherit the legacy application controller's broad workload grant.
            documents = [
                item
                for item in documents
                if not (
                    item["kind"] in {"Role", "RoleBinding"}
                    and item["metadata"]["name"] == "delegated-argocd"
                )
            ]
            documents += self.fence(delegation)
        return shared, stamp(documents, delegation)


def controllers(
    upstream: list[Document],
    namespace: str,
    delegation: Delegation,
    *,
    workflows: bool,
    minimal: bool = False,
) -> list[Document]:
    """Bind each vetted controller Role to its own service account."""
    documents = []
    for item in render_argo_controllers(
        upstream,
        consumer=delegation.consumer,
        namespace=namespace,
        workflows=workflows,
        minimal=minimal,
    ):
        name, kind = item["metadata"]["name"], item["kind"]
        if workflows and kind == "Role":
            # Controller settings stay in the system namespace; its workflow
            # permissions are independently bound in the consumer-managed one.
            delegated = copy.deepcopy(item)
            delegated["metadata"]["namespace"] = delegation.managed
            documents.extend(
                [
                    delegated,
                    binding(
                        f"delegated-{name}",
                        delegation.managed,
                        name,
                        {"argo-role": "argo", "argo-server-role": "argo-server"}[name],
                        namespace,
                    ),
                ]
            )
        documents.append(item)
    if not workflows:
        # Explicit namespace registration prevents an in-cluster informer from
        # requiring/watching cluster-wide resources it was never delegated.
        documents.append(
            resource(
                "Secret",
                "delegated-in-cluster",
                namespace,
                type="Opaque",
                stringData={
                    "name": delegation.consumer,
                    "server": "https://kubernetes.default.svc",
                    "namespaces": ",".join((*delegation.workload_namespaces, delegation.managed)),
                    "clusterResources": "false",
                    "config": json.dumps({}),
                },
            )
        )
        documents[-1]["metadata"]["labels"] = {"argocd.argoproj.io/secret-type": "cluster"}
    return documents
