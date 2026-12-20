"""Coordinate the reviewed local declarations without acquiring a runtime."""

from pathlib import Path

from .. import (  # noqa: TID252  Use the selected archive's public capabilities.
    argo_cd,
    argo_workflows,
    database,
    delegated_argo,
    isolated,
    network,
    perfeng,
)


def validate(
    root: Path,
    *,
    node_image: str,
    name: str = "perfeng-local",
    namespace: str = "argocd",
    owner: str = "k8s-infrastructure",
) -> str:
    """Return the command summary only after all checkout selections agree."""
    perfeng.validate_configuration(root, name, node_image)
    isolated.validate_configuration(root, node_image)
    network.validate_configuration(root)
    database.Assets(root).selection()
    version = argo_cd.validate_configuration(root, namespace, owner)
    workflow_release = argo_workflows.load_selection(root)
    delegated = delegated_argo.Assets(
        lambda: root / delegated_argo.compat.SELECTION_PATH
    ).selection()
    if delegated["workflows"] != workflow_release or delegated["argocd"]["version"] != version:
        raise ValueError("Legacy and delegated Argo selections require coordinated review")
    argo_workflows.validate_namespace(root, workflow_release["version"])
    return (
        f"Validated Perfeng and isolated consumer kind profiles, official Argo CD {version} bootstrap "
        f"and Argo Workflows {workflow_release['version']} selection."
    )
