"""Shared delegated argo inputs for provider and installation checks."""

from pathlib import Path

import yaml

from scripts.capabilities.argo_workflows.cli import CRDS
from scripts.capabilities.delegated_argo.policy import resource


def fixture_workflow_crd() -> dict:
    """Representative closed fields; the asset gate uses the complete pinned schema."""

    def obj(**properties):
        return {"type": "object", "properties": properties}

    schema = obj(
        spec=obj(
            workflowTemplateRef=obj(name={}, clusterScope={}),
            arguments=obj(
                parameters={"type": "array", "items": obj(name={}, value={}, valueFrom={})},
                artifacts={},
            ),
            suspend={},
            entrypoint={},
            podSpecPatch={},
        ),
        status=obj(phase={}),
    )
    return resource(
        "CustomResourceDefinition",
        "workflows.argoproj.io",
        None,
        spec={
            "group": "argoproj.io",
            "versions": [{"name": "v1alpha1", "schema": {"openAPIV3Schema": schema}}],
        },
    )


def fixture_assets() -> dict[str, list[dict]]:
    """Reviewed namespaced releases with a reduced shared schema for admission tests."""
    crds = [
        fixture_workflow_crd()
        if name == "workflows.argoproj.io"
        else resource("CustomResourceDefinition", name, None, spec={"group": "argoproj.io"})
        for name in sorted(CRDS)
    ]
    cd_crds = [
        resource("CustomResourceDefinition", name, None, spec={"group": "argoproj.io"})
        for name in (
            "applications.argoproj.io",
            "applicationsets.argoproj.io",
            "appprojects.argoproj.io",
        )
    ]

    for crd in [*crds, *cd_crds]:
        crd["apiVersion"] = "apiextensions.k8s.io/v1"
        crd["spec"]["scope"] = (
            "Cluster"
            if crd["metadata"]["name"] == "clusterworkflowtemplates.argoproj.io"
            else "Namespaced"
        )

    def namespaced(key):
        path = Path(__file__).parent / f"argo-{key}.yaml"
        return list(
            yaml.load_all(path.read_bytes(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        )

    return {
        "argocd": namespaced("argocd"),
        "argocd-apis": [*cd_crds, resource("ClusterRoleBinding", "must-never-apply", None)],
        "workflows": [
            *crds,
            {
                "apiVersion": "scheduling.k8s.io/v1",
                "kind": "PriorityClass",
                "metadata": {"name": "workflow-controller"},
                "value": 1_000_000,
            },
            *namespaced("workflows"),
        ],
    }
