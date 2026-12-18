"""Verify namespaced Argo releases and bind reviewed consumer fields locally."""

from __future__ import annotations

import re
from copy import deepcopy

from ._kustomize import digest, render_local
from ._manifests import Manifest

WORKFLOW_CRDS = frozenset(
    f"{name}.argoproj.io"
    for name in (
        "clusterworkflowtemplates",
        "cronworkflows",
        "workflowartifactgctasks",
        "workfloweventbindings",
        "workflows",
        "workflowtaskresults",
        "workflowtasksets",
        "workflowtemplates",
    )
)

_CD_CRDS = {"applications.argoproj.io", "applicationsets.argoproj.io", "appprojects.argoproj.io"}
_SHARED = {"CustomResourceDefinition", "PriorityClass"}
# SHA-256 of ordered, parsed objects. Output pins exclude only the checked
# consumer fields (see docs/delegated-argo.md, Offline controller rendering).
_SOURCE = {
    "argocd": "37a5c717c989f4f9c03efb279ac722da867297f2ff02d12a0d4df1d57b7f360c",
    "workflows": "37fac9c2a0bc358decb1a0b5a7de66aceb83fcbc3ee49a2c2c7194d70066e2d0",
}
_OUTPUT = {
    ("argocd", "base"): "8322e42e71d527fe29bc000c90fec441f279a79b669b38fbf334916b1f89f1a2",
    ("argocd", "minimal"): "8ee678887104f4c1438ba31a7e561f658de0c342795b4ce3959482a989eb0831",
    ("workflows", "base"): "ad87187e37e7fcc51215823c2acb7499ed0e80a585996c954f4d7fe370491882",
    ("workflows", "minimal"): "fece762519c8a19dfcfa4a4ef3534257c683ef70bd1c2f41b886dd0e6740af39",
}


def workflow_crd_names() -> tuple[str, ...]:
    """Return the exact ordered cluster-wide preflight inventory for the Workflows pilot."""
    return tuple(sorted(WORKFLOW_CRDS))


def shared_argo_apis(upstream: list[Manifest], *, workflows: bool) -> list[Manifest]:
    """Select only the reviewed shared APIs, never the cluster-wide CD installer."""
    return deepcopy(checked_apis(upstream, workflows=workflows))


def checked_apis(upstream: list[Manifest], *, workflows: bool) -> list[Manifest]:
    """Check the shared APIs without copying schemas when only verifying a release."""
    if workflows:
        _reviewed_inputs(upstream, "workflows")
    shared = [doc for doc in upstream if doc["kind"] in _SHARED]
    crds = [doc for doc in shared if doc["kind"] == "CustomResourceDefinition"]
    expected = WORKFLOW_CRDS if workflows else _CD_CRDS
    if len(crds) != len(expected) or {doc["metadata"]["name"] for doc in crds} != expected:
        raise ValueError("Shared Argo CRD inventory differs")
    for doc in crds:
        scope = (
            "Cluster"
            if doc["metadata"]["name"] == "clusterworkflowtemplates.argoproj.io"
            else "Namespaced"
        )
        if (
            doc["apiVersion"] != "apiextensions.k8s.io/v1"
            or doc["spec"].get("scope") != scope
            or doc["spec"].get("group") != "argoproj.io"
            or "namespace" in doc["metadata"]
        ):
            raise ValueError("Shared Argo CRD scope differs")
    priorities = [doc for doc in shared if doc["kind"] == "PriorityClass"]
    expected_priority = {
        "apiVersion": "scheduling.k8s.io/v1",
        "kind": "PriorityClass",
        "metadata": {"name": "workflow-controller"},
        "value": 1_000_000,
    }
    if priorities != ([expected_priority] if workflows else []):
        raise ValueError("Shared Argo priority class differs")
    return shared


def _reviewed_inputs(upstream: list[Manifest], component: str) -> list[Manifest]:
    inputs = [item for item in upstream if component == "argocd" or item["kind"] not in _SHARED]
    if digest(inputs) != _SOURCE[component]:
        raise ValueError("Argo namespaced release differs or requests unexpected cluster authority")
    return inputs


def _identity(doc: Manifest) -> tuple[str, str]:
    return doc["kind"], doc["metadata"]["name"]


def _check_target(doc: Manifest, consumer: str, namespace: str) -> None:
    # Normalize a private comparison copy only. All other fields, including
    # every RBAC rule, image, Service and ConfigMap reference, stay pinned.
    kind, name = _identity(doc)
    if doc["metadata"].pop("namespace", None) != namespace:
        raise ValueError("Argo controller namespace differs")
    if kind == "RoleBinding" and doc["subjects"][0].pop("namespace", None) != namespace:
        raise ValueError("Argo binding subject namespace differs")
    if kind in {"Deployment", "StatefulSet"}:
        pod = doc["spec"]["template"]["spec"]
        if pod["nodeSelector"].pop("k8s-infrastructure.io/consumer", None) != consumer:
            raise ValueError("Argo controller placement differs")
        if name in {"argo-server", "workflow-controller"}:
            args = pod["containers"][0]["args"]
            if args.pop(args.index("--managed-namespace") + 1) != consumer + "-releases":
                raise ValueError("Argo managed namespace differs")
    if (kind, name) == ("ConfigMap", "workflow-controller-configmap") and doc["data"].pop(
        "instanceID", None
    ) != consumer:
        raise ValueError("Argo workflow instance differs")


def render_argo_controllers(
    upstream: list[Manifest],
    *,
    consumer: str,
    namespace: str,
    workflows: bool,
    minimal: bool = False,
) -> list[Manifest]:
    """Validate verified installer data and return only the selected namespaced resources."""
    component = "workflows" if workflows else "argocd"
    profile = "minimal" if minimal else "base"
    expected = consumer + ("-workflow-system" if workflows else "-gitops-system")
    if (
        namespace != expected
        or len(namespace) > 63
        or not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", consumer)
    ):
        raise ValueError("Invalid Argo controller target")
    inputs = _reviewed_inputs(upstream, component)
    target = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": "render-target"},
        "data": {"consumer": consumer, "managed": consumer + "-releases"},
    }
    docs = render_local([*inputs, target], directory="argo", profile=profile, namespace=namespace)
    indexed = {_identity(doc): doc for doc in docs}
    if len(indexed) != len(docs) or indexed.keys() != {_identity(doc) for doc in [*inputs, target]}:
        raise ValueError("Rendered Argo inventory differs")
    ordered = [indexed[_identity(item)] for item in inputs]
    normalized = deepcopy(ordered)
    try:
        for doc in normalized:
            _check_target(doc, consumer, namespace)
    except (AttributeError, IndexError, KeyError, TypeError) as error:
        raise ValueError("Incomplete rendered Argo controller target") from error
    if digest(normalized) != _OUTPUT[component, profile]:
        raise ValueError("Rendered Argo controller authority or configuration differs")
    return ordered
